"""Foundry tests that open forks, run programs and read the environment: allowed, refused, and with forge's verdicts when
forge is there. Needs anvil, solc and ./stiletto. Everything stays on this machine."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
TOOL = os.path.abspath(os.path.join(ROOT, "stiletto"))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18845
ONE, TWO = f"http://127.0.0.1:{PORT}", f"http://127.0.0.1:{PORT + 1}"
ME = "0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266"
SOURCE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
interface Vm {
    struct FfiResult { int32 exitCode; bytes stdout; bytes stderr; }
    function createFork(string calldata) external returns (uint256); function createFork(string calldata, uint256) external returns (uint256);
    function createSelectFork(string calldata) external returns (uint256); function createSelectFork(string calldata, uint256) external returns (uint256);
    function selectFork(uint256) external; function activeFork() external view returns (uint256); function rollFork(uint256) external; function rollFork(uint256, uint256) external;
    function makePersistent(address) external; function isPersistent(address) external view returns (bool);
    function ffi(string[] calldata) external returns (bytes memory); function tryFfi(string[] calldata) external returns (FfiResult memory);
    function envString(string calldata) external view returns (string memory); function envUint(string calldata) external view returns (uint256); function envOr(string calldata, uint256) external view returns (uint256);
    function prank(address) external; function deal(address, uint256) external; function expectRevert() external;
}
contract Test { bool public IS_TEST = true; Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code"))))); }
contract Box { uint256 public x; address public owner = msg.sender; mapping(address => uint256) public held; function set(uint256 v) external { x = v; held[msg.sender] += v; } }
contract Kept { uint256 public n = 3; function add() external { ++n; } }
contract ForkTest is Test {
    Box constant BOX = Box(%(box)s); uint256 a; uint256 b; uint256 mine; Kept kept;
    function setUp() public { a = vm.createFork("one", 4); b = vm.createFork("two"); vm.selectFork(a); kept = new Kept(); }
    function test_state() public view { require(BOX.x() == 7 && block.number == 4 && block.chainid == 31337 && vm.activeFork() == a); }
    function test_switch() public { mine = 5; vm.selectFork(b); require(BOX.x() == 100 && block.chainid == 77 && mine == 5); vm.selectFork(a); require(BOX.x() == 7 && mine == 5); }
    function test_writes_stay_apart() public { BOX.set(1); vm.selectFork(b); require(BOX.x() == 100); BOX.set(2); vm.selectFork(a); require(BOX.x() == 1); vm.selectFork(b); require(BOX.x() == 2); }
    function test_roll() public { vm.rollFork(3); require(BOX.x() == 6 && block.number == 3); }
    function test_roll_other() public { vm.rollFork(b, 1); require(BOX.x() == 7); vm.selectFork(b); require(block.number == 1 && address(BOX).code.length > 0 && BOX.x() == 0); }
    function test_gone() public { vm.selectFork(b); require(address(kept).code.length == 0); }
    function test_persistent() public { vm.makePersistent(address(kept)); kept.add(); vm.selectFork(b); require(kept.n() == 4 && vm.isPersistent(address(kept))); kept.add(); vm.selectFork(a); require(kept.n() == 5); }
    function inner() external { vm.selectFork(b); BOX.set(9); revert("back"); }
    function test_after_revert() public { try this.inner() {} catch {} require(vm.activeFork() == b && BOX.x() == 100); vm.selectFork(a); require(BOX.x() == 7); }
    function test_nested_mapping() public { require(BOX.held(%(me)s) == 18); }
    function test_wrong() public view { require(BOX.x() == 8, "x"); }
    function test_any(uint96 v) public { uint256 was = BOX.x(); BOX.set(v); require(BOX.x() == v && was == 7); }
}
contract Ffi is Test {
    function words(string memory x, string memory y) internal pure returns (string[] memory w) { w = new string[](2); w[0] = x; w[1] = y; }
    function test_hex() public { require(keccak256(vm.ffi(words("echo", "0x1234"))) == keccak256(hex"1234")); }
    function test_text() public { require(keccak256(vm.ffi(words("echo", "hello"))) == keccak256("hello")); }
    function test_fails() public { require(vm.tryFfi(words("ls", "/no/such/folder")).exitCode != 0); }
    function bad() external { vm.ffi(words("ls", "/no/such/folder")); }
    function test_ffi_fails() public { try this.bad() { revert("no"); } catch {} }
    function test_secret() public { string[] memory w = new string[](3); w[0] = "sh"; w[1] = "-c"; w[2] = "echo x$STILETTO_SECRET"; require(keccak256(vm.ffi(w)) == keccak256("x")); }
}
contract Env is Test {
    function test_known() public view { require(keccak256(bytes(vm.envString("STILETTO_A"))) == keccak256("abc") && vm.envUint("STILETTO_N") == 12); }
    function test_or() public view { require(vm.envOr("STILETTO_NONE", uint256(5)) == 5); }
}
"""
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else f": {detail}"), flush=True)


def rpc(url, method, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    return json.load(urllib.request.urlopen(urllib.request.Request(url, body, {"content-type": "application/json"}), timeout=20)).get("result")


def solc(path, *more):
    out = subprocess.run(["solc", "--combined-json", "abi,bin,bin-runtime", "--evm-version", "cancun", "--optimize", path, *more], capture_output=True, text=True)
    if out.returncode:
        sys.exit(out.stderr)
    return {k.split(":")[1]: v for k, v in json.loads(out.stdout)["contracts"].items()}


def sent(url, **tx):
    h = rpc(url, "eth_sendTransaction", {"from": ME, "gas": "0x200000", **tx})
    while not (r := rpc(url, "eth_getTransactionReceipt", h)):
        time.sleep(0.05)
    return r


running = [subprocess.Popen(["anvil", "--port", str(PORT), "--silent"]), subprocess.Popen(["anvil", "--port", str(PORT + 1), "--chain-id", "77", "--silent"])]
try:
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "test"))
        path = os.path.join(d, "test", "Fork.t.sol")
        write = lambda box: open(path, "w").write(SOURCE % {"box": box, "me": "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"})
        write("address(1)")
        box = solc(path)["Box"]["bin"]
        for url, values in ((ONE, (5, 6, 7, 0)), (TWO, (100,))):
            for _ in range(100):
                try:
                    rpc(url, "eth_chainId")
                    break
                except OSError:
                    time.sleep(0.1)
            at = sent(url, data="0x" + box)["contractAddress"]
            for v in values:
                sent(url, to=at, data="0x60fe47b1" + hex(v)[2:].zfill(64))
        # Solidity wants the checksum.
        write(subprocess.run(["cast", "to-check-sum-address", at], capture_output=True, text=True, check=True).stdout.strip())
        for name, c in solc(path).items():
            os.makedirs(os.path.join(d, "out", "Fork.t.sol"), exist_ok=True)
            with open(os.path.join(d, "out", "Fork.t.sol", name + ".json"), "w") as f:
                json.dump({"abi": c["abi"], "bytecode": {"object": "0x" + c["bin"]}, "deployedBytecode": {"object": "0x" + c["bin-runtime"]}}, f)
        environment = {k: v for k, v in os.environ.items() if k != "ETH_RPC_URL"} | {"STILETTO_A": "abc", "STILETTO_N": "12", "STILETTO_SECRET": "hidden"}

        def fuzz(name, *more):
            r = subprocess.run([TOOL, "fuzz", os.path.join(d, "out", "Fork.t.sol", name + ".json"), "--json", "--runs", "60", *more], capture_output=True, text=True, env=environment, timeout=200)
            if r.returncode == 2:
                return {"error": r.stderr}
            return json.loads(r.stdout)

        chains = ["--chain", f"one={ONE}", "--chain", f"two={TWO}"]
        out = fuzz("ForkTest", *chains)
        check("forks", "error" not in out and [f["in"] for f in out["failures"]] == ["test_wrong()"] and not out.get("untested"), out)
        out = fuzz("ForkTest")
        check("a chain nobody allowed is not opened", "--chain NAME=URL" in out.get("error", ""), out)
        out = fuzz("Ffi", "--ffi")
        check("programs", "error" not in out and not out["failures"] and not out.get("untested"), out)
        out = fuzz("Ffi")
        check("no program runs unasked", len(out.get("untested", [])) == 5 and all("--ffi" in x for x in out["untested"]), out)
        out = fuzz("Env", "--env", "STILETTO_A", "--env", "STILETTO_N", "--env", "STILETTO_NONE")
        check("the environment", "error" not in out and not out["failures"] and not out.get("untested"), out)
        out = fuzz("Env", "--env", "STILETTO_A")
        check("only the variables named", len(out.get("untested", [])) == 2 and "--env STILETTO_N" in " ".join(out["untested"]), out)
        out = fuzz("ForkTest", *chains, "--solver", "z3", "--every-path") if shutil.which("z3") else {}
        check("every path stops short of a fork's unknown storage", all(not x.get("allTried") or x["paths"] for x in out.get("everyPath", [])), out)

        if shutil.which("forge"):
            with open(os.path.join(d, "foundry.toml"), "w") as f:
                f.write("\n".join(["[profile.default]", 'src = "test"', 'test = "test"', 'out = "forge-out"', f'solc = "{shutil.which("solc")}"', 'evm_version = "cancun"', "ffi = true", "[rpc_endpoints]", f'one = "{ONE}"', f'two = "{TWO}"', ""]))
            r = subprocess.run(["forge", "test", "--json", "--offline"], cwd=d, capture_output=True, text=True, env=environment)
            theirs = {t: v["status"] == "Success" for s in json.loads(r.stdout).values() for t, v in s["test_results"].items()}
            # forge hands programs the whole environment; Stiletto does not. And forge keeps what a failed call wrote to
            # the fork it had turned to, where Stiletto takes it back like any other write.
            different = {t for t, ok in theirs.items() if ok == (t == "test_wrong()")} - {"test_secret()", "test_after_revert()"}
            check(f"forge agrees on {len(theirs)} tests", len(theirs) >= 18 and not different, (different, r.stderr[-500:]))
        else:
            print("SKIPPED: forge is not installed, so its verdicts were not compared")
finally:
    for p in running:
        p.terminate()
        p.wait()
sys.exit(1 if failed else 0)
