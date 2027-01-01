"""Runs what `stiletto fuzz --poc` writes under `forge test`: every test must pass on the contract that was fuzzed, and
fail for lack of its fault on one without the fault. Needs forge, anvil, solc and ./stiletto."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
PORT = int(os.environ.get("PORT", "8655"))
URL = f"http://127.0.0.1:{PORT}/?key=SECRET"
START = 1_800_000_000
COINBASE = "0x00000000000000000000000000000000C0FfeE00"

# The contracts have their faults where FAULT is true. {number}, {time} and {chain} are of the block that is fuzzed.
SOURCE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
contract Property {
    mapping(address => uint256) since;
    uint256 asked;
    bool public open;
    bool transient busy;
    constructor() payable {}
    function enter() external payable { require(!busy && msg.value > 1 gwei && tx.origin == msg.sender); busy = true; since[msg.sender] = block.timestamp; }
    function leave(uint64 key) external { require(!busy && since[msg.sender] != 0 && block.timestamp >= since[msg.sender] + 1 days && key == 0xdeadbeefcafe); busy = true; open = FAULT; }
    function invariant_closed() external returns (bool) { asked++; return !open; }
    function invariant_closed_by_revert() external view { require(!open && asked == 0); }
    function property_never_held() external pure returns (bool) { return !FAULT; }
}
contract Assertion {
    address owner = msg.sender;
    function check(uint256 x) external view { require(msg.sender != owner); if (FAULT) assert(x != 77777777777); else require(x != 77777777777); }
    function old(uint32 x) external { if (x == 0xabcdef01) { if (FAULT) assembly { invalid() } uint256 left = gasleft(); while (left - gasleft() < 12e6) owner = address(0); } }
}
contract Profit {
    bool ready;
    uint256 paid;
    constructor() payable {}
    function setUp() external { ready = true; paid = address(this).balance; }
    function refund(uint256 n) external { require(ready && FAULT && n <= 1 ether); payable(msg.sender).transfer(n); }
    receive() external payable {}
}
contract Destroyed {
    constructor() payable {}
    function kill(bytes2 key) external { require(key == 0xbeef); if (FAULT) selfdestruct(payable(msg.sender)); else try this.undone() {} catch {} }
    function undone() external { this.inner(); revert(); }
    function inner() external { require(msg.sender == address(this)); selfdestruct(payable(address(0))); }
}
contract Delegating {
    address bomb; // Its code is ORIGIN SELFDESTRUCT.
    constructor() payable { bytes memory code = hex"6132ff5f526002601ef3"; address a; assembly { a := create(0, add(code, 32), mload(code)) } bomb = a; }
    function run() external { if (FAULT) { (bool ok,) = bomb.delegatecall(""); require(ok); } else { (bool ok,) = bomb.call(""); require(ok); } }
}
contract Surroundings {
    function look() external payable {
        assert(FAULT ? !same() : true);
    }
    function same() internal view returns (bool) {
        return block.number == {number} + 1 && block.timestamp == {time} + 1 && block.coinbase == {coinbase}
            && block.chainid == {chain} && block.blobbasefee == 1 && tx.gasprice == 0 && tx.origin == msg.sender && msg.sender.code.length == 0
            && msg.sender.balance + msg.value == 2 ** 90;
    }
}
contract Hostile { fallback() external payable { if (FAULT) assert(false); } }
"""
# What a contract's author could put in its ABI to get code into the file, or to keep it from compiling.
EVIL = "\n    }\n    function test_evil() public {}\n    function x() public { /*"
NAMES = ["a" + EVIL, "b\r}\u2028}\u2029}\u0085} test_evil() {", "*/ } contract Evil { function test_evil() public {} } /*", "SPDX-License-Identifier: MIT", "\"; } \\", "\u202e\u2066x",
         "forge-config: default.fuzz.runs = x", "n" * 5000]


def compile(source):
    out = json.loads(subprocess.run(["solc", "--standard-json"], text=True, capture_output=True, check=True, input=json.dumps({
        "language": "Solidity", "sources": {"C.sol": {"content": source}},
        "settings": {"optimizer": {"enabled": True}, "outputSelection": {"*": {"*": ["abi", "evm.bytecode.object", "evm.deployedBytecode.object"]}}}})).stdout)
    assert "contracts" in out, [e["formattedMessage"] for e in out["errors"] if e["severity"] == "error"]
    return {name: {"abi": c["abi"], "bytecode": {"object": "0x" + c["evm"]["bytecode"]["object"]}, "deployedBytecode": {"object": "0x" + c["evm"]["deployedBytecode"]["object"]}}
            for name, c in out["contracts"]["C.sol"].items() if c["evm"]["bytecode"]["object"]}


def both(**block):
    """The contracts with their faults, and without."""
    text = SOURCE
    for key, value in block.items():
        text = text.replace("{%s}" % key, str(value))
    return compile(text.replace("FAULT", "true")), compile(text.replace("FAULT", "false"))


def rpc(method, *params):
    ask = urllib.request.Request(URL, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), {"content-type": "application/json"})
    reply = json.load(urllib.request.urlopen(ask, timeout=10))
    assert "error" not in reply, (method, reply)
    return reply["result"]


def send(**transaction):
    """Sends from anvil's first account and waits for the receipt."""
    tx = rpc("eth_sendTransaction", {"from": rpc("eth_accounts")[0], **transaction})
    for _ in range(100):
        receipt = rpc("eth_getTransactionReceipt", tx)
        if receipt:
            assert receipt["status"] == "0x1", receipt
            return receipt
        time.sleep(0.05)
    raise AssertionError(f"{tx} was not mined")


def fuzz(*arguments):
    env = {k: v for k, v in os.environ.items() if k != "ETH_RPC_URL"}
    return subprocess.run([os.path.join(ROOT, "stiletto"), "fuzz", *arguments], text=True, capture_output=True, env=env)


def forge(project, **env):
    r = subprocess.run(["forge", "test", "--json"], cwd=project, text=True, capture_output=True, env={**os.environ, **env})
    assert r.stdout.startswith("{"), r.stdout[:3000] + r.stderr[:3000]
    return {os.path.basename(file.split(":")[0]).split(".")[0]: suite["test_results"] for file, suite in json.loads(r.stdout).items()}


def main():
    work = tempfile.mkdtemp()
    tests = os.path.join(work, "test")
    os.mkdir(tests)
    with open(os.path.join(work, "foundry.toml"), "w") as f:
        # The files must not depend on a project's own settings for these.
        f.write(f'[profile.default]\ntest = "test"\nsolc = "{shutil.which("solc")}"\nisolate = false\nevm_version = "cancun"\n')
    anvil = subprocess.Popen(["anvil", "--silent", "--port", str(PORT), "--chain-id", "4321", "--timestamp", str(START)])
    try:
        run(work, tests)
    finally:
        anvil.kill()
    shutil.rmtree(work)


def run(work, tests):
    wanted = {
        "Property": {"property_invariant_closed", "property_invariant_closed_by_revert", "property_property_never_held"}, "Assertion": {"assertion_check", "assertion_old"},
        "Profit": {"profit_refund"}, "Destroyed": {"selfdestruct_kill", "profit_kill"}, "Delegating": {"selfdestruct_run", "profit_run"}, "Surroundings": {"assertion_look"},
    }
    lacks = {"property": "the property holds", "assertion": "no assertion failed", "profit": "the senders gained no ether", "selfdestruct": "TARGET did not run SELFDESTRUCT"}
    files = {}
    repaired = {}

    def hunt(name, *arguments):
        path = os.path.join(tests, f"{name}.t.sol")
        r = fuzz(*arguments, "--runs", "20000", "--poc", path)
        assert r.returncode == 1 and f"wrote {path}" in r.stderr, (name, r.stdout, r.stderr)
        with open(path) as f:
            files[name] = f.read()

    def artifact(name, c):
        path = os.path.join(work, f"{name}.json")
        with open(path, "w") as f:
            json.dump(c, f)
        return path

    # Deployed from artifacts.
    broken, sound = both(number=1, time=1_700_000_000, coinbase="address(0)", chain=31337)
    for name in wanted:
        hunt(f"{name}Artifact", artifact(name, broken[name]), "--funds", "0" if name in ("Assertion", "Surroundings") else "5ether")
        repaired[f"{name}Artifact"] = ('CODE = hex"[0-9a-f]+"', f'CODE = hex"{sound[name]["bytecode"]["object"][2:]}"')

    # Deployed on a chain, which goes on after the block that was fuzzed.
    for _ in range(50):
        try:
            rpc("eth_chainId")
            break
        except OSError:
            time.sleep(0.1)
    number, now = 40, START + 1000
    broken, sound = both(number=number, time=now, coinbase=COINBASE, chain=4321)
    places = {}
    for name in wanted:
        for kind, c in (("broken", broken[name]), ("sound", sound[name])):
            payable = "0x0" if name in ("Assertion", "Surroundings") else hex(5 * 10**18)
            places[name, kind] = send(data=c["bytecode"]["object"], value=payable)["contractAddress"]
            if name == "Profit":
                send(to=places[name, kind], data="0x0a9254e4")
    rpc("anvil_mine", hex(number - 1 - int(rpc("eth_blockNumber"), 16)))
    rpc("anvil_setCoinbase", COINBASE)
    rpc("anvil_setNextBlockBaseFeePerGas", hex(7_000_000_000))
    rpc("evm_setNextBlockTimestamp", now)
    rpc("evm_mine")
    assert int(rpc("eth_blockNumber"), 16) == number
    rpc("anvil_mine", "0x5", "0x64")
    for place in places.values():
        rpc("anvil_setCode", place, "0x")
    rpc("evm_mine")
    for name in wanted:
        signatures = [f"{x['name']}({','.join(i['type'] for i in x['inputs'])})({','.join(o['type'] for o in x['outputs'])})"
                      for x in broken[name]["abi"] if x["type"] == "function" and x["name"] not in ("setUp", "open", "inner", "undone")]
        hunt(f"{name}Chain", places[name, "broken"], "--rpc", URL, "--block", str(number), *[a for s in signatures for a in ("--sig", s)])
        repaired[f"{name}Chain"] = ("TARGET = 0x[0-9a-fA-F]+", f'TARGET = address(bytes20(hex"{places[name, "sound"][2:]}"))')
        assert "SECRET" not in files[f"{name}Chain"] and str(PORT) not in files[f"{name}Chain"]

    # Code without an ABI or a constructor. The first destroys itself only where CLZ exists, from Osaka.
    hunt("OsakaCode", "0x5f1e5032ff", "--sig", "any()", "--no-profit")
    hunt("HostileCode", broken["Hostile"]["deployedBytecode"]["object"], "--sig", "any(string)")
    names = [{"type": "function", "name": n, "inputs": [{"type": "string", "name": "s"}], "outputs": [], "stateMutability": "payable"} for n in NAMES]
    names += [{"type": "function", "name": "invariant" + n, "inputs": [], "outputs": [], "stateMutability": "view"} for n in NAMES]
    hunt("HostileNames", artifact("Hostile", {**broken["Hostile"], "abi": names}))

    results = forge(work, ETH_RPC_URL=URL)
    assert set(results) == set(files), results.keys()
    passed = failed = 0
    for file, tested in results.items():
        for test, r in tested.items():
            assert r["status"] == "Success", (os.path.join(tests, file), test, r["reason"])
            passed += 1
        found = {re.sub(r"^test_\d+_|\(\)$", "", t) for t in tested}
        name = re.sub("Artifact$|Chain$", "", file)
        assert name not in wanted or found == wanted[name], (file, found)
    assert len(results["HostileNames"]) == 2 * len(NAMES) and not any("evil" in t and not re.match(r"test_\d+_", t) for t in results["HostileNames"])

    # The same calls on contracts without the faults.
    for file in files:
        path = os.path.join(tests, f"{file}.t.sol")
        if file not in repaired:
            os.remove(path)
            continue
        text, changes = re.subn(*repaired[file], files[file])
        assert changes == 1, file
        with open(path, "w") as f:
            f.write(text)
    for file, tested in forge(work, ETH_RPC_URL=URL).items():
        for test, r in tested.items():
            assert r["status"] == "Failure" and r["reason"] == lacks[test.split("_")[2]], (file, test, r["status"], r["reason"])
            failed += 1

    # A file that is there stays as it is, and nothing is written where nothing was found.
    there = os.path.join(tests, "ProfitChain.t.sol")
    with open(there) as f:
        before = f.read()
    r = fuzz(os.path.join(work, "Profit.json"), "--funds", "5ether", "--poc", there)
    with open(there) as f:
        assert r.returncode == 2 and "exists already" in r.stderr and f.read() == before, r.stderr
    absent = os.path.join(tests, "None.t.sol")
    r = fuzz(artifact("Sound", sound["Profit"]), "--funds", "5ether", "--runs", "500", "--poc", absent)
    assert r.returncode == 0 and not os.path.exists(absent), r.stderr
    print(f"poc: ok, {passed} tests pass where the faults are and {failed} fail where they are not")


if __name__ == "__main__":
    sys.exit(main())
