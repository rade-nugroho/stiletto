"""Decompiles contracts to Yul, compiles that again, and runs both on the same calls: success, return data, logs, calls made
and storage written must be the same. Gas may differ. Needs solc and ./stiletto.

With arguments it takes files of runtime code in hex instead, and calls the functions found in each with made-up data."""
import concurrent.futures
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STILETTO = os.path.join(ROOT, "stiletto")
HEAD = "// SPDX-License-Identifier: MIT\npragma solidity ^0.8.24;\n"
ME, OTHER, AT, AT2 = "0x" + "a1" * 20, "0x" + "b2" * 20, "0x" + "c0" * 20, "0x" + "c1" * 20
MODES = {"plain": [], "optimised": ["--optimize"], "ir": ["--via-ir", "--optimize"], "ir plain": ["--via-ir"], "many runs": ["--optimize", "--optimize-runs", "100000"], "old": ["--optimize", "--evm-version", "london"]}

SOURCES = {
    "Token": """contract Token {
        mapping(address => uint256) public balanceOf; mapping(address => mapping(address => uint256)) public allowance; uint256 public totalSupply; string public name; address public owner;
        event Transfer(address indexed from, address indexed to, uint256 v); event Note(string text, uint256[] list); error Short(uint256 has, uint256 wants);
        modifier mine() { require(owner == address(0) || msg.sender == owner, "not the owner of this token, which is a long message"); _; }
        function own() external mine { owner = msg.sender; }
        function mint(address to, uint256 n) external mine { totalSupply += n; balanceOf[to] += n; emit Transfer(address(0), to, n); }
        function transfer(address to, uint256 n) external returns (bool) { _move(msg.sender, to, n); return true; }
        function approve(address to, uint256 n) external returns (bool) { allowance[msg.sender][to] = n; return true; }
        function transferFrom(address from, address to, uint256 n) external returns (bool) { uint256 a = allowance[from][msg.sender]; if (a != type(uint256).max) { require(a >= n, "allowance"); unchecked { allowance[from][msg.sender] = a - n; } } _move(from, to, n); return true; }
        function _move(address from, address to, uint256 n) internal { uint256 b = balanceOf[from]; if (b < n) revert Short(b, n); balanceOf[from] = b - n; balanceOf[to] += n; emit Transfer(from, to, n); }
        function rename(string calldata s) external mine { name = s; uint256[] memory l = new uint256[](3); l[1] = bytes(s).length; emit Note(s, l); }
        function burn(uint256 n) external { balanceOf[msg.sender] -= n; totalSupply -= n; }
    }""",
    "Loops": """contract Loops {
        uint256[] public xs; uint256 public last; struct P { uint128 a; uint64 b; bool c; } P[] public ps; mapping(uint256 => uint256[]) public deep;
        function push(uint256 x) external { xs.push(x); } function pop() external { xs.pop(); }
        function sum(uint256[] calldata a) external pure returns (uint256 s) { for (uint256 i; i < a.length; ++i) { if (a[i] == 7) continue; if (a[i] == 9) break; s += a[i]; } }
        function nested(uint256 n, uint256 m) external pure returns (uint256 s) { unchecked { n %= 9; m %= 9; for (uint256 i; i < n; ++i) { for (uint256 j; j < m; ++j) { if (j == i) continue; if (j * i > 20) break; if (s > 300) return s; s += i * j + 1; } s ^= i; } } }
        function sort(uint256[] memory a) external pure returns (uint256[] memory) { for (uint256 i = 1; i < a.length; ++i) { uint256 k = a[i]; uint256 j = i; while (j > 0 && a[j - 1] > k) { a[j] = a[j - 1]; --j; } a[j] = k; } return a; }
        function collatz(uint256 x) external pure returns (uint256 n) { x = x % 1000 + 1; do { x = x % 2 == 0 ? x / 2 : 3 * x + 1; ++n; } while (x != 1 && n < 200); }
        function find(uint256 x) external returns (uint256) { for (uint256 i; i < xs.length; ++i) if (xs[i] == x) { last = i + 1; return i; } last = 0; return type(uint256).max; }
        function add(uint128 a, uint64 b, bool c) external { ps.push(P(a, b, c)); deep[b].push(a); deep[b].push(ps.length); } function change(uint256 i, uint64 b) external { P storage p = ps[i]; p.b += b; p.c = !p.c; delete deep[b]; }
        function swapped(uint256 a, uint256 b, uint256 n) external pure returns (uint256, uint256, uint256) { unchecked { uint256 c = 1; for (uint256 i; i < n % 12; ++i) { (a, b, c) = (b, c, a + b); } return (a, b, c); } }
        function labels(uint256 x) external pure returns (uint256 r) { unchecked { while (true) { x = x * 5 + 3; r++; if (x % 7 == 1) { if (x % 3 == 0) break; continue; } if (r > 40) return 1000 + r; for (uint256 k; k < 3; ++k) { if ((x >> k) % 11 == 2) return k; r += k; } } } }
    }""",
    "Branches": """contract Branches {
        enum Kind { A, B, C, D } Kind public kind; uint256 public a; int256 public b; bool public c; uint8 public small;
        function grade(uint256 x) external pure returns (uint256) { if (x < 10) { if (x < 5) return 1; else if (x == 7) return 2; } else if (x > 100) { if (x > 1000 && x % 2 == 0 || x == 777) return 3; } return 4; }
        function both(uint256 x, uint256 y) external returns (uint256 r) { if (x > y && (x - y > 10 || y == 0)) { a = x; r = 1; } else if (!(x == y) && x != 3) { a = y; r = 2; } a += r; }
        function set(Kind k) external { kind = k; if (k == Kind.B) a = 1; else if (k == Kind.C) { a = 2; b = -3; } else if (k == Kind.D) revert("no D"); else c = !c; }
        function signed(int256 x, int128 y) external returns (int256) { b = x / (y == 0 ? int256(1) : int256(y)); unchecked { b -= x % 7; b = b * y; } return b < 0 ? -b : b; }
        function narrow(uint8 x, int16 y, bytes4 z) external returns (uint8, int16, bytes4, bytes32) { small += x; y -= 3; return (small, y, z, bytes32(z) | bytes32(uint256(x))); }
        function power(uint256 x, uint8 n) external pure returns (uint256) { return x ** n; } function parts(uint256 x, uint256 y, uint256 m) external pure returns (uint256, uint256, uint256) { return (addmod(x, y, m), mulmod(x, y, m), x % m); }
        function bits(uint256 x, uint256 n) external pure returns (uint256, int256, uint256) { return (x << n, int256(x) >> n, ~x & (x ^ n) | (x >> 3)); }
        function asm(uint256 x) external pure returns (uint256 r) { assembly { switch x case 0 { r := 5 } case 1 { r := 6 } case 99 { mstore(0, 77) revert(0, 32) } default { r := byte(31, signextend(0, x)) } } }
        receive() external payable { a += msg.value; } fallback() external payable { b = int256(msg.data.length); }
    }""",
    "Recursion": """contract Recursion {
        mapping(uint256 => uint256) memo; uint256 public calls;
        function fib(uint256 n) internal returns (uint256) { calls++; if (n < 2) return n; if (memo[n] != 0) return memo[n]; uint256 r = fib(n - 1) + fib(n - 2); memo[n] = r; return r; }
        function fact(uint256 n) internal pure returns (uint256) { return n < 2 ? 1 : n * fact(n - 1); } function runFib(uint256 n) external returns (uint256) { return fib(n % 20); } function runFact(uint256 n) external pure returns (uint256) { return fact(n % 70); }
        function even(uint256 n) internal pure returns (bool) { return n == 0 || odd(n - 1); } function odd(uint256 n) internal pure returns (bool) { return n != 0 && even(n - 1); } function parity(uint256 n) external pure returns (bool, bool) { return (even(n % 30), odd(n % 30)); }
        function ack(uint256 m, uint256 n) internal pure returns (uint256) { if (m == 0) return n + 1; if (n == 0) return ack(m - 1, 1); return ack(m - 1, ack(m, n - 1)); } function runAck(uint256 m, uint256 n) external pure returns (uint256) { return ack(m % 3, n % 4); }
        function many(uint256 a, uint256 b, uint256 c, uint256 d) internal returns (uint256, uint256) { if (a == 0) return (b + c, d); (uint256 x, uint256 y) = many(a - 1, c, d, b); (uint256 z, uint256 w) = many(a / 2, y, x, a); calls += x; return (x + z, y + w + c); } function runMany(uint256 a, uint128 b, uint128 c) external returns (uint256, uint256) { return many(a % 6, b, c, 3); }
        function hanoi(uint256 n, uint8 a, uint8 b, uint8 c) internal returns (uint256) { if (n == 0) return 0; uint256 x = hanoi(n - 1, a, c, b); memo[a] += n; memo[b] += x; return x + 1 + hanoi(n - 1, c, b, a); } function runHanoi(uint256 n) external returns (uint256) { return hanoi(n % 6, 1, 2, 3); }
    }""",
    "Calls": """interface IT { function go(uint256) external returns (uint256); function view_(uint256) external view returns (uint256, string memory); }
    contract Calls {
        uint256 public got; string public why; bytes public raw; uint256 public depth; error Bad(uint256 code, string what);
        function go(uint256 x) external returns (uint256) { if (x % 5 == 0) revert("five"); if (x % 5 == 1) revert Bad(x, "one"); if (x % 5 == 2) { uint256 z = x - x; return x / z; } got = x; return x + 1; }
        function view_(uint256 x) external view returns (uint256, string memory) { require(x != 4, "four"); return (x + got, "a text that is longer than one word of memory"); }
        function attempt(uint256 x) external returns (uint256 r) { try this.go(x) returns (uint256 v) { r = v; } catch Error(string memory s) { why = s; r = 1; } catch Panic(uint256 c) { r = 1000 + c; } catch (bytes memory b) { raw = b; r = b.length; } }
        function look(uint256 x) external returns (uint256) { (uint256 a, string memory s) = this.view_(x); why = s; return a + bytes(s).length; }
        function low(address to, bytes calldata data) external payable returns (bool, bytes memory) { (bool ok, bytes memory r) = to.call{value: msg.value}(data); got = r.length; return (ok, r); }
        function borrow(address to, uint256 x) external returns (bytes memory) { (bool ok, bytes memory r) = to.delegatecall(abi.encodeCall(IT.go, (x))); if (!ok) assembly { revert(add(r, 32), mload(r)) } return r; }
        function probe(address to) external view returns (bool, uint256, bytes32) { (bool ok, ) = to.staticcall(abi.encodeWithSignature("got()")); return to == address(this) ? (ok, 0, bytes32(0)) : (ok, to.code.length, to.codehash); }
        function pay(address payable to, uint256 n) external { to.transfer(n); } function sendTo(address payable to, uint256 n) external returns (bool) { return to.send(n); } receive() external payable {}
        function make(uint256 x) external returns (address a, uint256 v) { Made m = new Made{salt: bytes32(x)}(x); a = address(m); v = m.x(); }
        function again(uint256 n) external returns (uint256) { depth++; if (n % 4 == 0) return depth; return this.again(n % 4 - 1) + n % 4; }
    }
    contract Made { uint256 public x; constructor(uint256 y) { require(y != 13, "unlucky"); x = y * 2; } }""",
    "Data": """contract Data {
        string public text; bytes public blob; mapping(string => uint256) public named; mapping(bytes32 => bytes) store; struct Item { uint256 id; string label; uint256[] parts; } Item[] items; uint256[4] public fixed4; uint8[40] public packed; event Raw(bytes32 indexed h, bytes b); event Anon(uint256 indexed a, int8 b) anonymous;
        function setText(string calldata s) external { text = s; named[s]++; } function setBlob(bytes calldata b) external { blob = b; store[keccak256(b)] = b; emit Raw(keccak256(b), b); }
        function joined(string memory a, bytes calldata b, uint8 c) external pure returns (bytes memory, bytes32) { return (abi.encodePacked(a, b, c, "-"), keccak256(abi.encode(a, c))); }
        function cut(bytes calldata b, uint256 from, uint256 to) external pure returns (bytes memory) { return b[from:to]; } function at(bytes memory b, uint256 i) external pure returns (bytes1) { b[i] = b[i] ^ 0x20; return b[i]; }
        function addItem(uint256 id, string memory label, uint256[] memory parts) external { items.push(Item(id, label, parts)); } function item(uint256 i) external view returns (Item memory) { return items[i]; } function dropItem() external { items.pop(); }
        function setFixed(uint256[4] calldata a, uint256 i) external { fixed4 = a; fixed4[i] += 1; for (uint256 k; k < 40; k += 7) packed[k] = uint8(a[k % 4]); } function grid(uint256[2][] memory g) external pure returns (uint256 s) { for (uint256 i; i < g.length; ++i) s += g[i][0] * g[i][1]; }
        function decode(bytes calldata b) external returns (uint256, address) { (uint256 a, address w, string memory s) = abi.decode(b, (uint256, address, string)); text = s; emit Anon(a, -3); return (a, w); }
        function env() external payable returns (address, address, uint256, uint256, uint256, bytes4) { return (msg.sender, address(this), msg.value, block.number, block.chainid, msg.sig); }
        uint256 transient temp; function passing(uint256 x) external returns (uint256) { temp = x; temp += 5; return temp; }
        function big() external pure returns (string memory) { return "A constant that is so long that compilers keep it in the code and copy it out instead of pushing it word by word, as they do with what is short."; }
    }""",
    "Deep": """contract Deep {
        uint256 public total; struct Q { uint256 a; uint256 b; uint256 c; uint256 d; uint256 e; uint256 f; } event Out(uint256 a, uint256 b, uint256 c, uint256 d, uint256 e);
        function wide(uint256 a, uint256 b, uint256 c, uint256 d, uint256 e, uint256 f) external returns (uint256 r) { unchecked { uint256 g = a * b + 1; uint256 h = c ^ d; uint256 i = e & f; for (uint256 k; k < 5; ++k) { g += h * k; h ^= i + a; i = g > h ? i + b : i * c; if (i % 13 == k) { total += f; emit Out(g, h, i, k, a + b + c + d + e + f); } r += g ^ h ^ i; } r += a + b + c + d + e + f; } }
        function packs(Q memory q, uint256 n) public pure returns (uint256 x, uint256 y) { unchecked { for (uint256 i; i < n % 5; ++i) { (q.a, q.b, q.c, q.d, q.e, q.f) = (q.b, q.c, q.d, q.e, q.f, q.a + i); x += q.a * q.c; y ^= q.e + q.d; } } }
        function mix(uint256 n, uint256 m) external returns (uint256) { (uint256 x, uint256 y) = packs(Q(n, m, 3, 4, 5, 6), n); (uint256 z, uint256 w) = packs(Q(m, n, x, y, 1, 2), m); total = w; unchecked { return x + y + z + w; } }
        function root(uint256 x) public pure returns (uint256 z) { unchecked { if (x == 0) return 0; uint256 k = (x + 1) / 2; z = x; while (k < z) { z = k; k = (x / k + k) / 2; } } }
        function price(uint128 a, uint128 b, uint64 fee) external returns (uint256 out) { require(a > 0 && b > 0, "empty"); uint256 left = uint256(a) * (1e18 - fee % 1e18) / 1e18; out = left * b / (uint256(a) + left); require(out < b, "too much"); total = root(out * left); assert(out <= b); }
    }""",
    "Pointers": """contract Pointers {
        function(uint256) internal pure returns (uint256) f; uint256 public r; function one(uint256 x) internal pure returns (uint256) { return x + 1; } function two(uint256 x) internal pure returns (uint256) { return x * 2; }
        function choose(bool b) external { f = b ? one : two; } function run(uint256 x) external returns (uint256) { r = f(x); return r; } function local(uint256 x, bool b) external pure returns (uint256) { function(uint256) internal pure returns (uint256) g = b ? one : two; return g(g(x)); }
    }""",
    "Small": """contract Small { fallback() external payable { assembly { calldatacopy(0, 0, calldatasize()) let n := msize() sstore(0, n) log1(0, calldatasize(), 7) if gt(calldatasize(), 40) { revert(0, 40) } return(0, calldatasize()) } } }""",
}
# The assembler has no such thing, but deployed code does.
ODD = {"empty stack": "50", "bad jump": "600456", "runs off the end": "6001600055", "unknown opcode": "60016000550c", "computed jump": "5f3560040156fe5b600760005560aa60005260206000f3", "loop that pushes": "5b6001600056", "jump into data": "6003565b00", "code as data": "6005600c60003960056000f3a1a2a3a4a5",
    "size and place": "385f52585f60205260405ff3".replace("5f6020", "602052").replace("526040", "6040"), "two returns": "5f35600f57600160005260206000f35b600260005260206000f3", "count zeros": "5f351e5f5260205ff3", "deep swap": "".join("60%02x" % i for i in range(20)) + "9e908f9f555f545f5260205ff3", "two ways into a loop": "5f35600d575b60015f54015f555b6001546001018060015560051160055700", "conditional height": "5f3580156009576007905b6011575f5ffd5b5f5260205ff3"}


class Node:
    def __init__(self, port):
        self.url = "http://127.0.0.1:%d" % port
        self.process = subprocess.Popen([STILETTO, "node", "--empty", "--port", str(port)], stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                self.ask("eth_chainId")
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("the node does not start")

    def ask(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        with urllib.request.urlopen(urllib.request.Request(self.url, body, {"content-type": "application/json"}), timeout=60) as r:
            out = json.loads(r.read())
        if "error" in out:
            raise RuntimeError("%s: %s" % (method, out["error"]))
        return out["result"]


def solc(args, source, name):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, name)
        open(path, "w").write(source)
        r = subprocess.run(["solc", *args, path], capture_output=True, text=True, timeout=300)
    return r.stdout if r.returncode == 0 else None, r.stderr


def recompiled(code):
    """The Yul for the code, what it compiles to, and what went wrong."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "code.hex")
        open(path, "w").write(code)
        r = subprocess.run([STILETTO, "decompile", path, "--yul"], capture_output=True, text=True, timeout=120)
    if r.returncode:
        return r.stdout, None, "stiletto: " + r.stderr[:300]
    out, err = solc(["--strict-assembly", "--bin"], r.stdout, "again.yul")
    return r.stdout, out and "0x" + out.strip().split("\n")[-1], err[:300]


def seen(call):
    """A traced call without gas."""
    keep = {k: call.get(k) for k in ("type", "from", "to", "value", "input", "output", "error", "logs", "writes")}
    # Why it halted may differ: a jump to nowhere has become INVALID.
    if keep["error"] and "revert" not in keep["error"]:
        # And so may what was done before, all of which is undone.
        return {"error": "halted"}
    keep["calls"] = [seen(c) for c in call.get("calls", [])]
    return keep


def history(node, code, calls):
    """What the calls do to a contract with this code, one after the other."""
    saved = node.ask("evm_snapshot")
    try:
        node.ask("anvil_setCode", AT, code)
        out = []
        for i, (data, value, sender) in enumerate(calls):
            # The most gas a transaction may have: the Yul needs more than the code did.
            node.ask("evm_setNextBlockTimestamp", 4_000_000_000 + i)
            tx = {"from": sender, "to": AT, "data": data, "value": hex(value), "gas": hex(16_700_000)}
            out.append(seen(node.ask("debug_traceCall", tx, "latest", {"tracer": "callTracer"})))
            node.ask("eth_sendTransaction", tx)
        return out
    finally:
        node.ask("evm_revert", saved)


def word(n):
    return "%064x" % (n % 2**256)


def made_up(rng, kind):
    """A value of an ABI type, as its head and, for a dynamic one, its tail."""
    small = rng.random() < 0.7
    if kind.endswith("]"):
        inner, size = kind[:-1].rsplit("[", 1)
        n = int(size) if size else rng.randrange(6)
        return (n if not size else None), [made_up(rng, inner) for _ in range(n)], inner
    if kind in ("string", "bytes"):
        return rng.randbytes(rng.choice([0, 1, 5, 31, 32, 33, 70])), None, None
    bits = int(re.sub(r"\D", "", kind) or 256)
    if kind == "address":
        return int(rng.choice([ME, OTHER, AT, AT2, "0x0", "0x4"]), 16), None, None
    if kind == "bool":
        return rng.randrange(2) if rng.random() < 0.95 else 2, None, None
    if kind.startswith("bytes"):
        return int.from_bytes(rng.randbytes(bits), "big") << (256 - 8 * bits), None, None
    x = rng.randrange(40) if small else rng.choice([rng.randrange(2**bits), 2**bits - 1, 2**(bits - 1), 777, 10**18, 2**128, 1001])
    if kind.startswith("int"):
        x = x % 2**bits
        x = x - 2**bits if x >= 2**(bits - 1) else x
        return -x if rng.random() < 0.3 and abs(x) < 2**(bits - 1) else x, None, None
    return x % 2**bits if rng.random() < 0.98 else x, None, None


def is_dynamic(kind):
    return kind in ("string", "bytes") or kind.endswith("[]") or kind.endswith("]") and is_dynamic(kind.rsplit("[", 1)[0])


def encode(kinds, values):
    heads, tails = [], []
    for k, v in zip(kinds, values):
        heads.append(None if is_dynamic(k) else encode_one(k, v))
        tails.append(encode_one(k, v) if is_dynamic(k) else "")
    at = sum(32 if h is None else len(h) // 2 for h in heads)
    out = ""
    for h, t in zip(heads, tails):
        out += word(at) if h is None else h
        at += len(t) // 2
    return out + "".join(tails)


def encode_one(kind, v):
    if kind.endswith("]"):
        n, items, inner = v
        return (word(n) if n is not None else "") + encode([inner] * len(items), items)
    if kind in ("string", "bytes"):
        b = v[0]
        return word(len(b)) + b.hex() + "00" * (-len(b) % 32)
    return word(v[0])


def calls_for(rng, functions, count):
    out = []
    for _ in range(count):
        selector, kinds, payable = rng.choice(functions)
        data = selector + encode(kinds, [made_up(rng, k) for k in kinds])
        chance = rng.random()
        if chance < 0.03:
            data = data[: rng.randrange(0, len(data) // 2 + 1) * 2]
        elif chance < 0.06 and len(data) > 80:
            i = 2 * rng.randrange(5, len(data) // 2)
            data = data[:i] + "%02x" % rng.randrange(256) + data[i + 2:]
        elif chance < 0.08:
            data = "0x" + rng.randbytes(rng.randrange(50)).hex()
        out.append((data, rng.randrange(1, 50) if rng.random() < (0.5 if payable else 0.03) else 0, rng.choice([ME, ME, OTHER])))
    return out


def compared(node, label, code, calls):
    """Prints and gives False when the code compiled again does anything else."""
    yul, again, why = recompiled(code)
    if not again:
        print("FAIL %s: %s" % (label, why))
        return None
    a, b = history(node, code, calls), history(node, again, calls)
    for (data, value, sender), x, y in zip(calls, a, b):
        if x != y:
            print("FAIL %s: %s value %d from %s\n  was %s\n  now %s" % (label, data[:300], value, sender, json.dumps(x)[:1500], json.dumps(y)[:1500]))
            return None
    return sum(1 for x in a if not x["error"]), sum(1 for x in a if x["error"])


# What the form for people must say of Token, however it was compiled.
SAID = ["return slot0[arg0];", "slot2 += arg1;", 'require(v0 >= arg2, "allowance");', "slot1[arg0][msg.sender] = unchecked(v0 - arg2);", "slot1[msg.sender][arg0] = arg1;",
        '"not the owner of this token, which is a long message"', "emit Transfer(0, arg0, arg1);", "slot0[msg.sender] -= arg0;"]


def readable(label, code):
    """Whether the form for people has what it must."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "code.hex")
        open(path, "w").write(code)
        text = subprocess.run([STILETTO, "decompile", path], capture_output=True, text=True, timeout=120, check=True).stdout
    missing = [x for x in SAID if x not in text]
    for x in missing:
        print("FAIL %s: the form for people lacks %s" % (label, x))
    return not missing


def compile_all(job):
    name, mode = job
    out, err = solc(["--combined-json", "bin-runtime,abi", *MODES[mode]], HEAD + SOURCES[name], name + ".sol")
    if out is None:
        # Some need the newer pipeline, or an opcode that an old version lacks.
        if "Stack too deep" in err or "not supported by the VM version" in err or "only available" in err or "transient" in err.lower() or "msize" in err:
            return name, mode, None, None
        raise SystemExit("%s does not compile: %s" % (name, err[:800]))
    c = next(v for k, v in json.loads(out)["contracts"].items() if k.endswith(":" + name))
    return name, mode, "0x" + c["bin-runtime"], c["abi"]


def main():
    started, failed, ran, good, bad = time.time(), 0, 0, 0, 0
    port = 20000 + os.getpid() % 20000
    node = Node(port)
    try:
        for a in (ME, OTHER, AT, AT2):
            node.ask("anvil_setBalance", a, hex(10**24))
        if len(sys.argv) > 1:
            jobs = [files_job(p) for p in sys.argv[1:]]
        else:
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                built = [b for b in pool.map(compile_all, [(n, m) for n in SOURCES for m in MODES]) if b[2]]
            jobs = []
            for name, mode, code, abi in built:
                functions = [(selector(f), [i["type"] for i in f["inputs"]], f["stateMutability"] == "payable") for f in abi if f["type"] == "function" and not any("tuple" in i["type"] for i in f["inputs"])] or [("0x12345678", ["uint256"], True)]
                jobs.append(("%s (%s)" % (name, mode), code, functions, 120))
                if name == "Token" and not readable("Token (%s)" % mode, code):
                    failed += 1
            for name, code in ODD.items():
                jobs.append((name, "0x" + code, [("0x", ["uint256"], True), ("0x", [], True)], 12))
        # Called by some of the contracts.
        node.ask("anvil_setCode", AT2, "0x" + "5f355f5260205ff3")
        for label, code, functions, count in jobs:
            out = compared(node, label, code, calls_for(random.Random(label), functions, count))
            ran += 1
            if out is None:
                failed += 1
            else:
                good, bad = good + out[0], bad + out[1]
    finally:
        node.process.terminate()
    print("%d contracts, %d differ or fail; %d calls that succeed and %d that do not did the same, in %d s" % (ran, failed, good, bad, time.time() - started))
    sys.exit(1 if failed else 0)


SELECTORS = {}


def selector(f):
    def kind(i):
        return "(" + ",".join(kind(c) for c in i["components"]) + ")" + i["type"][5:] if i["type"].startswith("tuple") else i["type"]
    text = "%s(%s)" % (f["name"], ",".join(kind(i) for i in f["inputs"]))
    if text not in SELECTORS:
        SELECTORS[text] = subprocess.run([STILETTO, "hash", "selector", text], capture_output=True, text=True, check=True).stdout.strip()
    return SELECTORS[text]


def files_job(path):
    code = open(path).read().strip()
    code = code if code.startswith("0x") else "0x" + code
    found = subprocess.run([STILETTO, "scan", path, "--json"], capture_output=True, text=True)
    rng = random.Random(path)
    shapes = [[], ["uint256"], ["address"], ["address", "uint256"], ["uint256", "uint256"], ["bytes32", "address"], ["bytes"], ["string"], ["uint256[]"], ["address", "address", "uint256"], ["uint256"] * 4, ["uint256"] * 8, ["address", "uint256", "bytes"], ["bytes32", "bytes"]]
    functions = [(f["selector"], rng.choice(shapes), rng.random() < 0.3) for f in json.loads(found.stdout)["functions"] for _ in range(4)] if found.returncode == 0 else []
    return os.path.basename(path)[-12:], code, functions or [("0x12345678", ["uint256"], True)], 60


if __name__ == "__main__":
    main()
