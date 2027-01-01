"""Runs Foundry-style tests with `stiletto fuzz` and checks which fail. Needs solc and ./stiletto, not forge: the verdicts
below are those `forge test` 1.8.4 gives."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
BASE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
interface Vm {
    function warp(uint256) external; function roll(uint256) external; function deal(address, uint256) external;
    function prank(address) external; function prank(address, address) external; function startPrank(address) external; function stopPrank() external;
    function expectRevert() external; function expectRevert(bytes4) external; function expectRevert(bytes calldata) external; function expectPartialRevert(bytes4) external;
    function expectEmit() external; function expectEmit(bool, bool, bool, bool) external; function expectEmit(bool, bool, bool, bool, address) external;
    function assume(bool) external pure; function addr(uint256) external pure returns (address); function sign(uint256, bytes32) external pure returns (uint8, bytes32, bytes32);
    function store(address, bytes32, bytes32) external; function load(address, bytes32) external view returns (bytes32); function etch(address, bytes calldata) external;
    function assertEq(uint256, uint256) external pure; function assertEq(address, address) external pure; function assertEq(uint256, uint256, string calldata) external pure; function assertEq(uint256[] calldata, uint256[] calldata) external pure;
    function assertLt(int256, int256) external pure; function assertTrue(bool) external pure; function assertApproxEqRel(uint256, uint256, uint256) external pure; function assertApproxEqAbs(int256, int256, uint256) external pure;
    struct Log { bytes32[] topics; bytes data; address emitter; }
    function recordLogs() external; function getRecordedLogs() external returns (Log[] memory); function snapshotState() external returns (uint256); function revertToState(uint256) external returns (bool);
    function mockCall(address, bytes calldata, bytes calldata) external; function mockCallRevert(address, bytes calldata, bytes calldata) external; function clearMockedCalls() external;
    function getCode(string calldata) external view returns (bytes memory); function deployCode(string calldata, bytes calldata) external returns (address);
    function readFile(string calldata) external view returns (string memory);
}
abstract contract Test {
    bool public IS_TEST = true;
    Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
}
contract Bank {
    event In(address indexed who, uint256 amount);
    error Poor(uint256 has, uint256 wants);
    mapping(address => uint256) public held; uint256 public total; address public owner = msg.sender; uint256 public immutable born = block.timestamp;
    function put() external payable { held[msg.sender] += msg.value; total += msg.value; emit In(msg.sender, msg.value); }
    function take(uint256 n) external { if (held[msg.sender] < n) revert Poor(held[msg.sender], n); held[msg.sender] -= n; if (n != 777) total -= n; payable(msg.sender).transfer(n); }
    function close() external view { require(msg.sender == owner, "not owner"); }
    function who() external view returns (address, address) { return (msg.sender, tx.origin); }
}
"""
GOOD = BASE + """
contract Made { address public by = msg.sender; }
library Sums { function twice(uint256 x) external pure returns (uint256) { return 2 * x; } }
contract Argued { uint256 public x; address public by = msg.sender; constructor(uint256 y) { x = Sums.twice(y); } }
contract Good is Test {
    event In(address indexed who, uint256 amount);
    Bank b; address constant A = address(0xa1); address constant B = address(0xb1);
    function setUp() public { vm.warp(1_000_000); vm.roll(77); vm.prank(A); b = new Bank(); vm.deal(B, 10 ether); }
    function test_setUp() public view { vm.assertEq(b.owner(), A); vm.assertEq(b.born(), 1_000_000); vm.assertEq(block.number, 77); vm.assertEq(address(this).balance, type(uint96).max); }
    function test_prank() public { vm.prank(B, A); (address s, address o) = b.who(); vm.assertEq(s, B); vm.assertEq(o, A); (s, o) = b.who(); vm.assertEq(s, address(this)); vm.assertEq(o, tx.origin); }
    function test_startPrank() public { vm.startPrank(B); b.put{value: 1 ether}(); b.put{value: 2 ether}(); vm.stopPrank(); vm.assertEq(b.held(B), 3 ether); vm.assertEq(B.balance, 7 ether); }
    function test_create2() public { vm.prank(B); Made m = new Made{salt: bytes32(uint256(5))}(); vm.assertEq(m.by(), B); vm.assertEq(address(m), address(uint160(uint256(keccak256(abi.encodePacked(bytes1(0xff), B, bytes32(uint256(5)), keccak256(type(Made).creationCode))))))); }
    function test_reverts() public { vm.expectRevert(abi.encodeWithSelector(Bank.Poor.selector, 0, 5)); b.take(5); vm.expectPartialRevert(Bank.Poor.selector); b.take(5); vm.expectRevert(bytes("not owner")); b.close(); vm.expectRevert(); b.close(); }
    function test_emits() public { vm.expectEmit(); emit In(address(this), 5); b.put{value: 5}(); vm.expectEmit(true, false, false, false, address(b)); emit In(address(this), 9); b.put{value: 5}(); }
    function test_signs() public pure { (uint8 v, bytes32 r, bytes32 s) = vm.sign(77, keccak256("hi")); vm.assertEq(ecrecover(keccak256("hi"), v, r, s), vm.addr(77)); }
    function test_state() public { vm.store(address(b), bytes32(uint256(2)), bytes32(uint256(uint160(B)))); vm.assertEq(b.owner(), B); vm.etch(address(0x99), address(b).code); vm.assertEq(address(0x99).code.length, address(b).code.length); }
    function test_near() public pure { vm.assertApproxEqRel(100, 101, 0.01e18); vm.assertApproxEqAbs(-1, 1, 2); vm.assertLt(-5, 3); uint256[] memory x = new uint256[](2); vm.assertEq(x, new uint256[](2)); }
    function test_order_a() public { b.put{value: 1}(); vm.assertEq(b.total(), 1); }
    function test_order_b() public { b.put{value: 2}(); vm.assertEq(b.total(), 2); }
    function testFuzz_assume(uint256 x) public { vm.assume(x > 0 && x < 1e20); vm.deal(address(this), x); b.put{value: x}(); vm.assertEq(b.held(address(this)), x); }
    function test_recordedLogs() public { vm.recordLogs(); b.put{value: 5}(); vm.prank(B); b.put{value: 6}(); Vm.Log[] memory l = vm.getRecordedLogs(); vm.assertEq(l.length, 2); vm.assertEq(l[1].emitter, address(b)); vm.assertEq(l[1].topics.length, 2); vm.assertEq(address(uint160(uint256(l[1].topics[1]))), B); vm.assertEq(abi.decode(l[1].data, (uint256)), 6); vm.assertEq(vm.getRecordedLogs().length, 0); }
    function test_snapshot() public { b.put{value: 1}(); uint256 s = vm.snapshotState(); b.put{value: 2}(); vm.warp(9); vm.assertTrue(vm.revertToState(s)); vm.assertEq(b.total(), 1); vm.assertEq(block.timestamp, 1_000_000); b.put{value: 4}(); vm.revertToState(s); vm.assertEq(b.total(), 1); }
    function test_mocks() public { vm.mockCall(address(b), abi.encodeCall(b.held, (A)), abi.encode(42)); vm.mockCallRevert(address(b), abi.encodeCall(b.owner, ()), "gone"); vm.assertEq(b.held(A), 42); vm.assertEq(b.held(B), 0); vm.expectRevert(bytes("gone")); b.owner(); vm.clearMockedCalls(); vm.assertEq(b.held(A), 0); vm.mockCall(address(0x55), abi.encodeCall(b.total, ()), abi.encode(7)); vm.assertEq(Bank(address(0x55)).total(), 7); }
    function test_artifacts() public { Argued m = Argued(vm.deployCode("Good.sol:Argued", abi.encode(21))); vm.assertEq(m.x(), 42); vm.assertEq(m.by(), address(this)); vm.assertEq(keccak256(vm.getCode("Made")) == keccak256(type(Made).creationCode) ? 1 : 0, 1); vm.assertEq(Sums.twice(4), 8); }
    function helper() external pure { assert(false); }
}"""
BAD = BASE + """
contract Bad is Test {
    event In(address indexed who, uint256 amount);
    Bank b;
    function setUp() public { b = new Bank(); }
    function test_eq() public pure { vm.assertEq(1, 2, "one is two"); }
    function test_rel() public pure { vm.assertApproxEqRel(100, 102, 0.01e18); }
    function test_abs() public pure { vm.assertApproxEqAbs(-2, 1, 2); }
    function test_signed() public pure { vm.assertLt(3, -5); }
    function test_noRevert() public { vm.expectRevert(); b.put(); }
    function test_otherRevert() public { vm.expectRevert(bytes("nope")); b.take(1); }
    function test_selectorAlone() public { vm.expectRevert(Bank.Poor.selector); b.take(1); }
    function test_nothingFollows() public { vm.expectRevert(); }
    function test_otherEvent() public { vm.expectEmit(); emit In(address(this), 6); b.put{value: 5}(); }
    function test_noEvent() public { vm.expectEmit(); emit In(address(this), 6); b.who(); }
    function test_revert() public pure { revert("plain"); }
    function test_marked() public { vm.store(address(vm), bytes32("failed"), bytes32(uint256(1))); }
    function testFuzz_small(uint256 x) public pure { vm.assertTrue(x < 1e30); }
    function test_lacking() public view { vm.readFile("/etc/passwd"); }
}"""
HANDLED = BASE + """
contract Handler is Test {
    Bank b; constructor(Bank x) { b = x; }
    function put(uint8 who, uint64 n) external { address a = address(uint160(0xa0) + who % 3); vm.deal(a, n); vm.prank(a); b.put{value: n}(); }
    function take(uint8 who, uint256 n) external { address a = address(uint160(0xa0) + who % 3); n = n % (b.held(a) + 1); vm.prank(a); b.take(n); }
    function never() external { vm.store(address(vm), bytes32("failed"), bytes32(uint256(1))); }
}
contract Handled is Test {
    struct FuzzSelector { address addr; bytes4[] selectors; }
    Bank b; Handler h; uint256 touched;
    function setUp() public { b = new Bank(); h = new Handler(b); }
    function targetContracts() external view returns (address[] memory t) { t = new address[](1); t[0] = address(h); }
    function targetSelectors() external view returns (FuzzSelector[] memory t) { t = new FuzzSelector[](1); t[0].addr = address(h); t[0].selectors = new bytes4[](2); t[0].selectors[0] = Handler.put.selector; t[0].selectors[1] = Handler.take.selector; }
    function helper() external { touched++; }
    function invariant_total() public view { vm.assertEq(b.total(), address(b).balance); }
    function invariant_untouched() public view { vm.assertEq(touched, 0); }
}"""
OPEN = BASE + """
contract Open is Test { // Names no target, so that all it made is one.
    Bank b;
    function setUp() public { b = new Bank(); vm.warp(5000); }
    function invariant_small() public view { vm.assertTrue(b.total() < 0.5 ether); }
    function invariant_time() public view { vm.assertTrue(block.timestamp >= 5000); }
}"""


def build(out, name, source):
    """Writes artifacts where Foundry does."""
    asked = {"language": "Solidity", "sources": {name + ".sol": {"content": source}}, "settings": {
        "optimizer": {"enabled": True}, "outputSelection": {"*": {"*": ["abi", "evm.bytecode", "evm.deployedBytecode.object"]}}}}
    built = json.loads(subprocess.run(["solc", "--standard-json"], text=True, capture_output=True, check=True, input=json.dumps(asked)).stdout)
    folder = os.path.join(out, name + ".sol")
    os.makedirs(folder)
    for contract, c in built["contracts"][name + ".sol"].items():
        with open(os.path.join(folder, contract + ".json"), "w") as f:
            json.dump({"abi": c["abi"], "bytecode": {"object": "0x" + c["evm"]["bytecode"]["object"], "linkReferences": c["evm"]["bytecode"]["linkReferences"]},
                       "deployedBytecode": {"object": "0x" + c["evm"]["deployedBytecode"]["object"]}}, f)
    return os.path.join(folder, name + ".json")


def main():
    out = tempfile.mkdtemp()
    try:
        cases = [("Good", GOOD, set()),
                 ("Bad", BAD, {"test_" + x + "()" for x in ("eq rel abs signed noRevert otherRevert selectorAlone nothingFollows otherEvent noEvent revert marked").split()}
                  | {"testFuzz_small(uint256)"}),
                 ("Handled", HANDLED, {"invariant_total()"}), ("Open", OPEN, {"invariant_small()"})]
        for name, source, failing in cases:
            ran = subprocess.run([os.path.join(ROOT, "stiletto"), "fuzz", build(out, name, source), "--runs", "3000", "--json"], text=True, capture_output=True, timeout=60)
            assert ran.returncode == (1 if failing else 0), (name, ran.returncode, ran.stderr)
            got = json.loads(ran.stdout)
            assert {f["in"] for f in got["failures"]} == failing and len(got["failures"]) == len(failing), (name, got["failures"])
            assert got.get("untested", []) == (["test_lacking() needs vm.readFile"] if name == "Bad" else []), (name, got.get("untested"))
            if name == "Handled":
                steps = got["failures"][0]["steps"]
                assert [s["call"] for s in steps] == ["put(uint8,uint64)", "take(uint8,uint256)"] and steps[1]["args"][1] == "777", steps
            if name == "Bad":
                assert next(f for f in got["failures"] if f["in"] == "test_eq()")["reason"] == "one is two: 1 != 2"
    finally:
        shutil.rmtree(out)
    print("foundry tests: ok")


if __name__ == "__main__":
    sys.exit(main())
