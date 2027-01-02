"""Goes every path through functions with `--every-path`. A function with a fault must never be said to have none on any
path: either the fault is found, or something is named that was not followed. Needs solc, z3 and ./stiletto."""
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
if not shutil.which("z3"):
    print("SKIPPED: z3 is not installed, so nothing of --every-path was checked")
    sys.exit(0)

HEAD = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
interface Vm {
    function assume(bool) external pure; function prank(address) external; function deal(address, uint256) external; function store(address, bytes32, bytes32) external; function load(address, bytes32) external view returns (bytes32);
    function assertEq(uint256, uint256) external pure; function assertTrue(bool) external pure; function warp(uint256) external; function getBlockTimestamp() external view returns (uint256); function expectRevert() external; function expectRevert(bytes calldata) external; function expectEmit() external; function mockCall(address, bytes calldata, bytes calldata) external;
}
contract Test { bool public IS_TEST = true; Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code"))))); }
contract Token {
    mapping(address => uint256) public held; uint256 public total; mapping(address => mapping(address => uint256)) public allowed;
    error Short(uint256 has, uint256 wants);
    function mint(address to, uint256 n) external { held[to] += n; total += n; }
    function send(address to, uint256 n) external { if (held[msg.sender] < n) revert Short(held[msg.sender], n); held[msg.sender] -= n; held[to] += n; }
    function sendBadly(address to, uint256 n) external { uint256 a = held[msg.sender]; uint256 b = held[to]; require(a >= n); unchecked { held[msg.sender] = a - n; held[to] = b + n; } }
}
"""
# No path fails, and every one can be followed.
SOUND = """
contract Sound is Test {
    Token t; address constant A = address(0xA1); address constant B = address(0xB2); uint256[] xs; struct Pair { uint256 a; uint256 b; } mapping(uint256 => Pair) pairs;
    function setUp() public { t = new Token(); t.mint(A, 1e24); t.mint(B, 5); xs.push(7); xs.push(8); pairs[3] = Pair(1, 2); }
    function test_send(address to, uint256 n) public { vm.assume(n <= 1e24 && to != A); uint256 b = t.held(to); vm.prank(A); t.send(to, n); vm.assertEq(t.held(A), 1e24 - n); vm.assertEq(t.held(to), b + n); }
    function test_self(uint256 n) public { vm.assume(n <= 1e24); vm.prank(A); t.send(A, n); vm.assertEq(t.held(A), 1e24); }
    function test_short(uint256 n) public { vm.assume(n > 1e24); vm.prank(A); vm.expectRevert(); t.send(B, n); }
    function test_abs(int256 x) public pure { vm.assume(x != type(int256).min); int256 y = x < 0 ? -x : x; vm.assertTrue(y >= 0); }
    function test_max(uint256 a, uint256 b, uint256 c) public pure { uint256 m = a > b ? a : b; m = m > c ? m : c; vm.assertTrue(m >= a && m >= b && m >= c && (m == a || m == b || m == c)); }
    function test_half(uint128 a, uint128 b) public pure { uint256 m = (uint256(a) + b) / 2; vm.assertTrue(m <= a || m <= b); }
    function test_item(uint256 i) public view { if (i < 2) vm.assertTrue(xs[i] >= 7); }
    function test_pair(uint256 k) public view { vm.assertTrue(k == 3 || pairs[k].b == 0); }
    function test_loop(uint8 n) public pure { vm.assume(n < 6); uint256 s; for (uint256 i; i < n; ++i) s += i; vm.assertTrue(s <= 10); }
    function test_try(uint256 n) public { vm.prank(B); try t.send(A, n) { vm.assertTrue(n <= 5); } catch { vm.assertTrue(n > 5); } }
    function test_why(uint256 n) public { vm.prank(B); try t.send(A, n) {} catch (bytes memory e) { vm.assertTrue(e.length == 68); } }
    function test_other(address who, uint256 n) public { vm.assume(who != A); vm.assume(n <= t.held(who)); vm.prank(who); t.send(B, n); vm.assertEq(t.held(A), 1e24); }
    function test_zero(address who) public view { vm.assertTrue(who == A || who == B || t.held(who) == 0); }
    function test_bytes(bytes memory b) public pure { if (b.length > 3 && b[2] == 0x41) vm.assertTrue(uint8(b[2]) == 65); }
}"""
# Each has a fault on some path, many where a search that forgets something would not look.
FAULTY = """
contract Faulty is Test {
    Token t; address constant A = address(0xA1); address constant B = address(0xB2); address constant C = 0x1234567890123456789012345678901234567890; uint256[] xs; struct Pair { uint256 a; uint256 b; } mapping(uint256 => Pair) pairs; mapping(bytes32 => uint256) odd; uint256[40] many;
    function setUp() public { t = new Token(); t.mint(A, 1e24); t.mint(C, 77); t.mint(address(0), 3); xs.push(7); xs.push(9); pairs[0x1234567] = Pair(1, 2); odd[keccak256("x")] = 5; vm.store(address(this), bytes32(uint256(0xabcdef0123)), bytes32(uint256(9))); many[33] = 4; }
    function test_self(address to, uint256 n) public { vm.assume(n > 0 && n <= 1e24); vm.prank(A); t.sendBadly(to, n); vm.assertEq(t.held(A), to == A ? 1e24 : 1e24 - n); }
    function test_holder(address who) public view { vm.assertTrue(who == A || t.held(who) == 0); }
    function test_first(address who) public view { vm.assertTrue(t.held(who) != 0); }
    function test_same(uint256 a) public { slot0[0] = 5; slot0[a] = 6; vm.assertTrue(slot0[0] == 6); }
    function test_alias(uint256 a) public { slot0[3] = 5; slot0[a] = 6; vm.assertTrue(slot0[3] == 5); }
    function test_far(uint256 a) public { far[address(0xBEEF)][9] = 5; far[address(uint160(a))][9] = 6; vm.assertTrue(far[address(0xBEEF)][9] == 5); }
    function test_kept(uint256 a) public { vm.store(address(t), bytes32(uint256(5)), bytes32(a)); vm.assertTrue(uint256(vm.load(address(t), bytes32(uint256(5)))) * 2 != 0x2468ace02468ace02468); }
    function test_clock(uint256 a) public { vm.warp(a); vm.assertTrue(vm.getBlockTimestamp() != 987654321); }
    uint256 seed = 0x1234567890abcdef1;
    function test_seed(uint256 a) public view { unchecked { vm.assertTrue(keccak256(abi.encode(a * 2 + 1, "salt")) != keccak256(abi.encode(seed, "salt"))); } }
    function test_seed2(uint256 a) public view { if (keccak256(abi.encode(a)) == keccak256(abi.encode(seed))) revert(); }
    function test_hashes(uint256 a, uint256 b) public pure { unchecked { vm.assertTrue(uint256(keccak256(abi.encode(a))) - uint256(keccak256(abi.encode(b ^ 99))) != 0); } }
    function test_word(uint256 a) public pure { vm.assertTrue(keccak256(abi.encode(a)) != 0x036b6384b5eca791c62761152d0c79bb0604c104a5fb6f4eb0703f3154bb3db0); }
    mapping(uint256 => uint256) slot0; mapping(address => mapping(uint256 => uint256)) far;
    function test_log(uint256 n) public { vm.expectEmit(); emit Sent(0); this.shout(n); }
    function shout(uint256 n) external { emit Sent(n); }
    event Sent(uint256 n);
    function test_mock(uint256 n) public { vm.mockCall(address(t), abi.encodeWithSelector(t.held.selector, address(uint160(0x999))), abi.encode(uint256(1))); vm.assertTrue(t.held(address(uint160(n))) != 1); }
    function test_prank(address who, uint256 n) public { vm.prank(who); t.send(B, n); vm.assertTrue(n != 70); }
    function test_member(uint256 k) public view { vm.assertTrue(pairs[k].b == 0); }
    function test_item(uint256 i) public view { vm.assume(i < 2); vm.assertTrue(xs[i] == 7); }
    function test_few(uint256 i) public view { vm.assume(i < 40); vm.assertTrue(many[i] == 0); }
    function test_raw(uint256 k) public view { uint256 v; assembly { v := sload(k) } vm.assume(k > 100 && k < 1e30); vm.assertTrue(v == 0); }
    function test_odd(bytes32 k) public view { vm.assertTrue(odd[k] == 0); }
    function test_power(uint8 n) public pure { vm.assume(n < 200); unchecked { vm.assertTrue(uint256(2) ** n != 2 ** 133); } }
    function test_place(uint256 i) public pure { uint256[5] memory m = [uint256(1), 1, 1, 0, 1]; vm.assertTrue(m[i % 5] == 1); }
    function test_length(uint256[] memory x) public pure { vm.assertTrue(x.length != 1); }
    function test_text(string memory x) public pure { vm.assertTrue(bytes(x).length == 0); }
    function test_gas(uint256 x) public view { uint256 g = gasleft(); uint256 s; for (uint256 i; i < (x & 3); ++i) s = uint256(keccak256(abi.encode(s))); vm.assertTrue(g - gasleft() < 900); }
    function test_target(address a) public view { vm.assume(a != address(0)); vm.assertTrue(a.code.length == 0); }
    function test_call(address a) public { (bool ok, bytes memory r) = a.call(abi.encodeWithSignature("total()")); vm.assertTrue(!ok || r.length == 0); }
    function test_hash(uint256 x) public pure { vm.assertTrue(uint256(keccak256(abi.encode(x))) % 4 != 3); }
    function test_sha(uint256 x) public pure { vm.assertTrue(uint256(sha256(abi.encode(x))) % 4 != 3); }
    function test_made(uint256 x) public { Kept k = new Kept(x); vm.assertTrue(k.y() != 12345); }
    function test_deal(uint256 x) public { vm.deal(B, x); vm.assertTrue(B.balance != 12345); }
    function test_pay(uint256 x) public { vm.deal(address(this), 1000); (bool ok, ) = payable(B).call{value: x}(""); vm.assertTrue(ok); }
    function test_time(uint256 x) public { vm.warp(x); vm.assertTrue(block.timestamp != 987654321); }
    function test_sender(address who) public { vm.prank(who); t.send(B, 0); vm.assertTrue(who != C); }
    function test_expect(uint256 n) public { vm.prank(A); vm.expectRevert(abi.encodeWithSelector(Token.Short.selector, 1e24, 1e24 + 5)); t.send(B, n); }
    function test_late(uint256 n) public pure { uint256 s; for (uint256 i; i < n && i < 70; ++i) s += i; vm.assertTrue(s != 2016); }
    function test_dyn(bytes memory b) public pure { vm.assertTrue(b.length != 33); }
    function test_signed(int8 a, int8 b) public pure { unchecked { int8 c = a + b; vm.assertTrue(!(a > 0 && b > 0) || c > 0); } }
    function test_copy(uint256 n) public pure { vm.assume(n < 64); bytes memory b = new bytes(64); b[40] = 0x01; bytes memory c = new bytes(64); assembly { mcopy(add(c, 32), add(b, 32), n) } vm.assertTrue(c[40] == 0); }
    function test_many(uint256 k) public { for (uint256 i; i < 70; ++i) many[i % 40] = i; vm.assertTrue(k >= 40 || many[k] != 69); }
}
contract Kept { uint256 immutable x; constructor(uint256 v) { x = v; } function y() external view returns (uint256) { return x; } }
"""
# Outside a test suite: assertions, a property, a payment, time.
PLAIN = """
contract Plain {
    uint256 x = 1; uint256 immutable born = block.timestamp; mapping(address => uint256) paid;
    function good(uint256 a) external pure { unchecked { assert(a == 0 || a * 2 / 2 == a || a > 2 ** 255 - 1); } }
    function bad(uint256 a) external pure { assert(a != 0x1234567890abcdef); }
    function set(uint256 a) external { require(a != 7); x = a; }
    function pay() external payable { paid[msg.sender] += msg.value; assert(msg.value != 123456789); }
    function rich() external payable { require(address(this).balance != 31337); }
    function late() external { assert(block.timestamp - born != 7777777); }
    function keep(uint256 a) external { require(a > 5); paid[address(uint160(a))] = 1; }
    function invariant_x() external view returns (bool) { return x != 7; }
}
contract Breaks { uint256 x; function set(uint256 a) external { unchecked { x = a * 3; } } function invariant_x() external view returns (bool) { return x != 21000000000000000000003; } }
"""
PLAIN_WANTED = {"good(uint256)": "all", "bad(uint256)": "failed", "set(uint256)": "all", "pay()": "failed", "rich()": "some", "late()": "failed", "keep(uint256)": "all"}
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "FAIL  ") + name + (f": {detail}" if detail else ""), flush=True)


def explore(path, *more):
    run = subprocess.run([os.path.join(ROOT, "stiletto"), "fuzz", path, "--json", "--every-path", "--solver", "z3", "--runs", "1", *more], capture_output=True, text=True, timeout=600)
    if run.returncode == 2:
        sys.exit(f"stiletto failed: {run.stderr}")
    out = json.loads(run.stdout)
    faults = {f["in"] for f in out["failures"]}
    # What plain fuzzing found before is not gone through again.
    found = {x["function"]: ("failed" if x.get("failed") else "all" if x["allTried"] else "some" if x.get("notFollowed") else "lengths", x) for x in out.get("everyPath", [])}
    return faults, found


with tempfile.TemporaryDirectory() as d:
    source = os.path.join(d, "Every.sol")
    with open(source, "w") as f:
        f.write(HEAD + SOUND + FAULTY + PLAIN)
    for more in (["--optimize"], ["--via-ir", "--optimize"]):
        subprocess.run(["solc", "--evm-version", "cancun", "--combined-json", "abi,bin,bin-runtime", "--overwrite", "-o", d, source, *more], check=True, capture_output=True)
        made = {k.split(":")[1]: v for k, v in json.load(open(os.path.join(d, "combined.json")))["contracts"].items()}
        for name, c in made.items():
            with open(os.path.join(d, name + ".json"), "w") as f:
                json.dump({"abi": c["abi"], "bytecode": {"object": "0x" + c["bin"]}, "deployedBytecode": {"object": "0x" + c["bin-runtime"]}}, f)
        names = ["Sound", "Faulty", "Plain", "Breaks"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            ran = dict(zip(names, pool.map(lambda n: explore(os.path.join(d, n + ".json")), names)))
        how = " ".join(more)
        faults, found = ran["Sound"]
        check(f"Sound {how}", not faults and len(found) == 14, sorted(faults))
        for name, (said, x) in sorted(found.items()):
            check(f"Sound {name}", said == ("lengths" if "bytes" in name else "all"), f"{x['paths']} paths {x.get('notFollowed', '')}")
        faults, found = ran["Faulty"]
        tests = [x["name"] for x in json.loads(json.dumps(made["Faulty"]["abi"])) if x.get("name", "").startswith("test_")]
        for name in tests:
            said, x = next(((s, x) for f, (s, x) in found.items() if f.startswith(name + "(")), ("failed", {}))
            limits = x.get("notFollowed", []) + x.get("alwaysTheSame", [])
            hit = any(f.startswith(name + "(") for f in faults)
            check(f"Faulty {name}", hit or (said in ("some", "lengths") and bool(limits)), "found" if hit else f"{said}: {limits}")
        faults, found = ran["Plain"]
        for name, wanted in PLAIN_WANTED.items():
            said = "failed" if name in faults else found.get(name, ("missing", {}))[0]
            check(f"Plain {name}", said == wanted, f"{said}, wanted {wanted} {found.get(name, ('', {}))[1].get('notFollowed', '')}")
        check("a property that one call breaks", ran["Breaks"][0] == {"invariant_x()"}, ran["Breaks"][0])
    # Over MCP an agent may ask for it, but only when the server has a solver.
    for start, wanted in ((["--solver", "z3"], True), ([], False)):
        asks = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "fuzz", "arguments": {"target": os.path.join(d, "Plain.json"), "runs": 1, "everyPath": True}}}]
        run = subprocess.run([os.path.join(ROOT, "stiletto"), "mcp", *start], input="".join(json.dumps(x) + "\n" for x in asks), capture_output=True, text=True, timeout=200)
        result = json.loads(run.stdout.splitlines()[-1]).get("result", {"isError": True})
        check(f"mcp {' '.join(start)}", (not result.get("isError") and "everyPath" in json.loads(result["content"][0]["text"])) if wanted else bool(result.get("isError")))
sys.exit(1 if failed else 0)
