"""Talks to `stiletto mcp` as a client does: handshake, tool list, good calls and bad ones. Needs solc and ./stiletto."""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
SOURCE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Vault {
    mapping(address => uint256) public balances;
    bool entered;
    constructor() payable {}
    function deposit() external payable { balances[msg.sender] += msg.value; }
    function take(uint256 n) external { require(n < 1 ether && msg.sender != address(0)); payable(msg.sender).transfer(n); }
    function kill() external { selfdestruct(payable(msg.sender)); }
}"""


OWNED = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Owned {
    address immutable owner = msg.sender;
    uint256[9] fixedList; uint256[] list;
    function kill() external { require(msg.sender == owner); selfdestruct(payable(msg.sender)); }
    function put(uint256 i, uint256 v) external { fixedList[i] = v; }
    function set(uint256 i, uint256 v) external { list[i] = v; }
    function raw(uint256 at, uint256 v) external { assembly { sstore(at, v) } }
}"""


def compiled(folder, name, source):
    """The path of an artifact as Foundry writes it."""
    built = json.loads(subprocess.run(
        ["solc", "--standard-json"], text=True, capture_output=True, check=True,
        input=json.dumps({"language": "Solidity", "sources": {"V.sol": {"content": source}},
                          "settings": {"outputSelection": {"*": {"*": ["abi", "evm.bytecode.object", "evm.deployedBytecode"]}}}})).stdout)
    c = built["contracts"]["V.sol"][name]
    path = os.path.join(folder, name + ".json")
    deployed = c["evm"]["deployedBytecode"]
    with open(path, "w") as f:
        json.dump({"abi": c["abi"], "bytecode": {"object": "0x" + c["evm"]["bytecode"]["object"]},
                   "deployedBytecode": {"object": "0x" + deployed["object"], "immutableReferences": deployed.get("immutableReferences", {})}}, f)
    return path


def main():
    work = tempfile.mkdtemp()
    artifact = compiled(work, "Vault", SOURCE)
    owned = compiled(work, "Owned", OWNED)

    env = {k: v for k, v in os.environ.items() if k != "ETH_RPC_URL"}
    server = subprocess.Popen([os.path.join(ROOT, "stiletto"), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    count = 0

    def send(message):
        server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        server.stdin.flush()

    def ask(method, params):
        nonlocal count
        count += 1
        send({"id": count, "method": method, "params": params})
        reply = json.loads(server.stdout.readline())
        assert reply["id"] == count, reply
        return reply

    def call(name, **arguments):
        r = ask("tools/call", {"name": name, "arguments": arguments})["result"]
        return r.get("isError", False), r["content"][0]["text"]

    hello = ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})
    assert hello["result"]["serverInfo"]["name"] == "stiletto"
    send({"method": "notifications/initialized"})

    tools = {t["name"]: t for t in ask("tools/list", {})["result"]["tools"]}
    assert set(tools) == {"map", "scan", "source", "decompile", "disassemble", "encode", "decode", "hash", "trace", "call", "fuzz"}
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())

    assert call("hash", kind="selector", value="transfer(address,uint256)") == (False, "0xa9059cbb")
    bad, data = call("encode", signature="f(uint256[],bool)", args=["[1,2]", "true"])
    assert not bad
    assert json.loads(call("decode", data=data, signature="f(uint256[],bool)")[1]) == [["1", "2"], True]

    # An immutable owner is zero in an artifact, and an index is no free choice of slot.
    bad, text = call("scan", target=owned)
    kinds = {(f["kind"], f.get("selector")) for f in json.loads(text)["findings"]}
    raw = call("hash", kind="selector", value="raw(uint256,uint256)")[1]
    assert not bad and kinds == {("controlled-storage-slot", raw)}, text
    bad, text = call("decompile", target=owned, function="put(uint256,uint256)")
    assert not bad and "function put(uint256 arg0, uint256 arg1)" in text and "] = arg1;" in text and "kill" not in text, text
    bad, text = call("decompile", target=owned)
    assert not bad and "require(msg.sender == address(immutable_" in text and "selfdestruct(msg.sender);" in text, text
    bad, text = call("decompile", target=owned, yul=True)
    assert not bad and 'object "Decompiled"' in text and "// kill()" in text, text
    assert call("decompile", target=owned, function="none()")[0]
    bad, text = call("map", target=artifact, **{"as": ["bridge"]})
    drawn = json.loads(text)["map"]
    assert not bad and [k["kind"] for k in drawn["kinds"]] == ["bridge"] and drawn["functions"][0]["callerCheckSeen"] is False, text
    asked = {(q["code"], a["in"]) for q in drawn["ask"] for a in q.get("at", [])}
    assert ("DS-03", "take(uint256)") in asked and any(q["code"] == "BR-01" and "at" not in q for q in drawn["ask"]), text
    assert call("map", target=artifact, **{"as": ["no such kind"]})[0]
    bad, text = call("scan", target=artifact)
    kinds = {f["kind"] for f in json.loads(text)["findings"]}
    assert not bad and "unprotected-selfdestruct" in kinds, text
    page = json.loads(call("disassemble", target=artifact, count=3)[1])
    assert len(page["instructions"]) == 3 and page["more"]

    bad, text = call("fuzz", target=artifact, funds="5ether", runs=2000)
    failures = {f["kind"]: f for f in json.loads(text)["failures"]}
    assert not bad and {"profit", "selfdestruct"} <= set(failures), text
    assert failures["selfdestruct"]["steps"][-1]["call"] == "kill()"

    # Every mistake is an answer, and the server goes on.
    for name, arguments in [
        ("scan", {"target": "0x" + "11" * 20}), ("scan", {"target": "/no/such/file"}), ("scan", {"target": "0xzz"}), ("encode", {"signature": "f(uint257)"}),
        ("encode", {"signature": "f(uint8)", "args": ["256"]}), ("decode", {"data": "0x", "signature": "f(uint8)"}), ("hash", {"kind": "md5", "value": ""}),
        ("trace", {"tx": "0x00"}), ("fuzz", {"target": "0x00"}), ("scan", {"wrong": 1}),
    ]:
        bad, text = call(name, **arguments)
        assert bad and text, (name, arguments, text)
    assert "error" in ask("tools/call", {"name": "no_such_tool", "arguments": {}})
    assert call("hash", kind="keccak", value="")[1].startswith("0xc5d24601")

    server.stdin.close()
    assert server.wait(timeout=10) == 0
    print("mcp: ok")


if __name__ == "__main__":
    sys.exit(main())
