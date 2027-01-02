"""Fuzzes contracts whose faults chance does not find, without and with `--solver z3`. Needs solc, z3 and ./stiletto."""
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
if not shutil.which("z3"):
    print("SKIPPED: z3 is not installed, so nothing of --solver was checked")
    sys.exit(0)

VM = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
interface Vm {
    function assume(bool) external pure; function warp(uint256) external; function prank(address) external; function store(address, bytes32, bytes32) external; function load(address, bytes32) external view returns (bytes32);
    function assertEq(uint256, uint256) external pure; function assertNotEq(bytes32, bytes32) external pure; function assertLt(int256, int256) external pure; function assertLe(uint256, uint256, string calldata) external pure;
    function assertTrue(bool) external pure; function assertApproxEqAbs(uint256, uint256, uint256) external pure; function expectRevert() external;
}
"""
# Each contract with the functions whose faults only the solver finds.
CONTRACTS = {
    # Arithmetic that hides the wanted value from comparisons.
    "Sums": (["linear(uint256)", "pair(uint256,uint256)", "packed(uint256)", "wraps(uint256,uint256)", "signed(int64,int256)", "use(uint256)", "rest(uint256)", "modular(uint256)"], """
contract Sums {
    uint256 a;
    function linear(uint256 x) external pure { unchecked { assert(x * 3 + 7 != 0xdeadbeefcafebabe1234); } }
    function pair(uint256 x, uint256 y) external pure { assert(!(x > 1e18 && x ^ y == 0x123456789abcdef && y & 0xffff == 0x4242)); }
    function packed(uint256 w) external pure { assert(!(uint64(w >> 192) == 0x1122334455667788 && uint64(w) == 0x99aabbccddeeff00)); }
    function wraps(uint256 n, uint256 p) external pure { unchecked { assert(!(n > 1e6 && p == 1e18 && n * p < 1e6)); } }
    function signed(int64 x, int256 y) external pure { assert(!(x < -1000 && int256(x) * 3 == y - 11 && y % 1000 == -7)); }
    function set(uint256 x) external { a = x * 5 + 1; }
    function use(uint256 y) external view { assert(!(a > 1e20 && y * 7 == a + 3)); }
    function rest(uint256 x) external pure { assert(!(x > 1e30 && x % 1000003 == 77 && x / 1e12 % 1009 == 5)); }
    function modular(uint256 x) external pure { assert(mulmod(x, 7, 1000000007) != 123456789 || x < 1e40); }
}"""),
    # Memory by the byte, hashes of it, and mappings.
    "Bytes": (["joined(uint32,uint96,address)", "blob(bytes)", "hashed(uint256)", "spend(uint256,uint256)", "list(uint256[3])", "late(uint256)"], """
contract Bytes {
    uint256 seed = 0x1234567890abcdef1; mapping(uint256 => uint256) held; mapping(uint256 => mapping(address => uint256)) deep;
    function joined(uint32 a, uint96 b, address c) external pure {
        bytes32 w = bytes32(abi.encodePacked(a, b, bytes16(bytes20(c))));
        assert(w << 16 != bytes32(uint256(0x22331122334455667788990011aabbccddeeff00112233445566778899aa) << 16));
    }
    function blob(bytes calldata b) external pure { if (b.length >= 32 && b[3] == 0x42 && b[17] == 0x99) assert(bytes4(b[20:24]) != 0xfeedf00d); }
    function hashed(uint256 x) external view { assert(keccak256(abi.encode(x * 2 + 1, "salt")) != keccak256(abi.encode(seed, "salt"))); }
    function put(uint256 id, uint256 v) external { require(v < 1e30); held[id] = v * 3; deep[id][msg.sender] = v; }
    function spend(uint256 id, uint256 v) external view { assert(!(held[id] > 1e20 && held[id] == v * 2 + 9 && id > 1e9)); }
    function list(uint256[3] memory x) external pure { assert(!(x[0] + x[1] == 1e21 + 1 && x[1] + x[2] == 2e21 && x[0] * 2 == x[2])); }
    uint256 opened;
    function open() external { opened = block.timestamp; }
    function late(uint256 x) external view { assert(!(opened != 0 && block.timestamp - opened == 1234567 && x == opened * 3)); }
}"""),
    # A property that returns its verdict, a payment, and a token that pays whoever sends to himself.
    "Values": (["invariant_sum()", "pay()", "invariant_total()"], """
contract Values {
    uint256 x; uint256 y; mapping(address => uint256) held; uint256 paid;
    function setX(uint256 v) external { x = v; }
    function setY(uint256 v) external { y = v; }
    function invariant_sum() external view returns (bool) { unchecked { return x * 7 + y != 0xabcdef0123456789abcdef || x < 1e9; } }
    function pay() external payable { unchecked { assert(msg.value * 9 + 5 != 1e18 - 14); } }
    function mint(address to) external { if (held[to] == 0) { held[to] = 1000; paid += 1000; } }
    function move(address from, address to, uint256 n) external { uint256 a = held[from]; uint256 b = held[to]; require(a >= n && n > 990 && uint160(to) > 1e40); held[from] = a - n; held[to] = b + n; if (from == to) paid += 1; }
    function invariant_total() external view returns (bool) { return paid % 1000 == 0; }
}"""),
}
# The same through a proxy of a kind that keeps its implementation in the code.
PROXY = """
contract Behind {
    uint256 a;
    function set(uint256 x) external { a = x * 5 + 1; }
    function use(uint256 y) external view { assert(!(a > 1e20 && y * 7 == a + 3)); }
}
contract Front {
    address immutable to = address(new Behind());
    fallback() external payable { address t = to; assembly { calldatacopy(0, 0, calldatasize()) let ok := delegatecall(gas(), t, 0, calldatasize(), 0, 0) returndatacopy(0, 0, returndatasize()) if iszero(ok) { revert(0, returndatasize()) } return(0, returndatasize()) } }
}"""
SUITE = """
contract Token {
    mapping(address => uint256) public held;
    function mint(address to, uint256 n) external { held[to] += n; }
    function send(address to, uint256 n) external { uint256 a = held[msg.sender]; uint256 b = held[to]; require(a >= n); unchecked { held[msg.sender] = a - n; held[to] = b + n; } }
    function fee(uint256 n) external pure returns (uint256) { return n % 1000003 == 41 ? n / 100 - 1 : n / 100; }
}
contract Suite {
    bool public IS_TEST = true;
    Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    Token t; address constant A = address(0xA1A1a1a1A1A1A1A1A1a1a1a1a1a1A1A1a1A1a1a1);
    function setUp() public { t = new Token(); t.mint(A, 1e24); }
    function test_self(address to, uint256 n) public { vm.assume(n > 0 && n < 1e20 && to != address(0)); vm.prank(A); t.send(to, n); vm.assertEq(t.held(A), to == A ? 1e24 : 1e24 - n); }
    function test_fee(uint256 n) public view { vm.assume(n > 1e18 && n < 1e30); vm.assertEq(t.fee(n), n / 100); }
    function test_signed(int256 x) public pure { vm.assume(x > -1e40 && x < 1e40); vm.assertLt(x * 3 - 5, 1e40 - 7); }
    function test_differ(uint256 x) public pure { vm.assertNotEq(bytes32(x ^ 0x123456789abcdef123), bytes32(uint256(0xfedcba9876543210ff))); }
    function test_near(uint256 x) public pure { vm.assume(x < 1e30 && x > 1e25 && x % 7 == 3); uint256 y = x % 100003 == 12 ? x + 11 : x; vm.assertApproxEqAbs(x, y, 10); }
    function test_warp(uint256 when) public { vm.assume(when > 1e9 && when < 1e12); vm.warp(when); vm.assertTrue(block.timestamp % 1000033 != 998); }
    function test_store(uint256 x) public { vm.store(address(t), bytes32(uint256(5)), bytes32(x)); vm.assertTrue(uint256(vm.load(address(t), bytes32(uint256(5)))) * 2 != 0x2468ace02468ace02468); }
    function test_refused(uint256 x) public { if (x * 3 == 0x333333333333333333) vm.expectRevert(); t.send(A, 0); }
    function test_holds(uint256 x, uint256 y) public pure { vm.assume(x < 1e30 && y < 1e30); vm.assertLe(x, x + y, "sum"); vm.assertTrue((x + y) * 2 == x * 2 + y * 2); }
    function test_holds_by_hash(uint256 x) public pure { vm.assertNotEq(keccak256(abi.encode(x)), keccak256(abi.encode(x ^ 1))); }
}"""
SUITE_FAULTS = ["test_self(address,uint256)", "test_fee(uint256)", "test_differ(uint256)", "test_near(uint256)", "test_warp(uint256)", "test_store(uint256)", "test_refused(uint256)", "test_signed(int256)"]
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "FAIL  ") + name + (f": {detail}" if detail else ""), flush=True)


def fuzz(path, *more):
    run = subprocess.run([os.path.join(ROOT, "stiletto"), "fuzz", path, "--json", *more], capture_output=True, text=True, timeout=300)
    if run.returncode == 2:
        sys.exit(f"stiletto failed: {run.stderr}")
    out = json.loads(run.stdout)
    return sorted({f["in"] for f in out["failures"]}), out, run.stderr


with tempfile.TemporaryDirectory() as d:
    source = os.path.join(d, "Hard.sol")
    with open(source, "w") as f:
        f.write(VM + "".join(c for _, c in CONTRACTS.values()) + PROXY + SUITE)
    subprocess.run(["solc", "--combined-json", "abi,bin,bin-runtime", "--optimize", "-o", d, source], check=True, capture_output=True)
    made = {k.split(":")[1]: v for k, v in json.load(open(os.path.join(d, "combined.json")))["contracts"].items()}
    for name, c in made.items():
        with open(os.path.join(d, name + ".json"), "w") as f:
            json.dump({"abi": c["abi"], "bytecode": {"object": "0x" + c["bin"]}, "deployedBytecode": {"object": "0x" + c["bin-runtime"]}}, f)
    cases = [(n, sorted(w), []) for n, (w, _) in CONTRACTS.items()]
    cases += [("Front", ["use(uint256)"], ["--sig", "set(uint256)", "--sig", "use(uint256)"]), ("Suite", sorted(SUITE_FAULTS), [])]
    for name, wanted, more in cases:
        path = os.path.join(d, name + ".json")
        plain, out, _ = fuzz(path, *more)
        check(f"{name}: chance alone", "solver" not in out, f"finds {len(plain)} of {len(wanted)}")
        got, out, err = fuzz(path, "--solver", "z3", *more)
        s = out["solver"]
        check(f"{name}: with z3", got == wanted and not err, f"missing {sorted(set(wanted) - set(got))}, unexpected {sorted(set(got) - set(wanted))}, {s} {err}")
        check(f"{name}: no mismatch", "mismatches" not in s)

    # Every path: a fault is found, or something is named that was not followed. These need another call first.
    later = {"use(uint256)", "late(uint256)", "spend(uint256,uint256)"}
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        ran = list(pool.map(lambda c: fuzz(os.path.join(d, c[0] + ".json"), "--solver", "z3", "--every-path", "--runs", "1", *c[2]), cases))
    for (name, wanted, _), (got, out, _) in zip(cases, ran):
        silent = [x["function"] for x in out.get("everyPath", []) if x["function"] in set(wanted) - later and x.get("allTried")]
        check(f"{name}: no fault passes for none", not silent, silent)

    # The failures as tests for forge, which knows nothing of z3.
    if shutil.which("forge"):
        os.mkdir(os.path.join(d, "test"))
        with open(os.path.join(d, "foundry.toml"), "w") as f:
            f.write(f'[profile.default]\nsrc = "test"\ntest = "test"\nsolc = "{shutil.which("solc")}"\nevm_version = "cancun"\n')
        fuzz(os.path.join(d, "Bytes.json"), "--solver", "z3", "--poc", os.path.join(d, "test", "Bytes.t.sol"))
        ran = json.loads(subprocess.run(["forge", "test", "--json", "--offline"], cwd=d, capture_output=True, text=True).stdout)
        tests = [t["status"] for suite in ran.values() for t in suite["test_results"].values()]
        check("--poc", tests == ["Success"] * 6, tests)
    else:
        print("SKIPPED: forge is not installed, so --poc was not checked")

    # A program that is missing, is no solver, or never answers.
    path = os.path.join(d, "Values.json")
    plain = fuzz(path, "--runs", "500")[1]
    sleeper = os.path.join(d, "sleeper")
    with open(sleeper, "w") as f:
        f.write("#!/bin/sh\n/bin/sleep 100 & /bin/sleep 100\n")
    os.chmod(sleeper, 0o755)
    for program in ("no-such-solver", "cat", sleeper):
        begun = time.time()
        _, out, err = fuzz(path, "--runs", "500", "--solver", program)
        said = out.pop("solver")
        check(f"--solver {os.path.basename(program)}", out == plain and said["failed"] and said["questions"] == 0 and "did not help" in err and time.time() - begun < 20, err.strip())

    # Over MCP only whoever starts the server names the program.
    for start, arguments, wanted in ((["--solver", "z3"], {}, True), ([], {}, False), ([], {"solver": "z3"}, None)):
        asks = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "fuzz", "arguments": {"target": path, "runs": 500, **arguments}}}]
        server = subprocess.Popen([os.path.join(ROOT, "stiletto"), "mcp", *start], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        for x in asks:
            server.stdin.write(json.dumps(x) + "\n")
            server.stdin.flush()
            reply = json.loads(server.stdout.readline()) if "id" in x else None
        server.stdin.close()
        server.wait(timeout=10)
        result = reply.get("result", {"isError": True})
        refused = bool(result.get("isError"))
        check(f"mcp {' '.join(start)} {arguments}", refused if wanted is None else not refused and ("solver" in json.loads(result["content"][0]["text"])) == wanted)
sys.exit(1 if failed else 0)
