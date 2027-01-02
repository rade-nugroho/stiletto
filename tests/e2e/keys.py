"""Keystores and signatures that `cast wallet` and Stiletto must both accept. Needs cast and ./stiletto. Makes its own
keys in a temporary folder."""
import json
import os
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
TOOL = os.path.join(ROOT, "stiletto")
PHRASE = "test test test test test test test test test test test junk"
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else f": {detail}"), flush=True)


def run(*argv):
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.stdout.strip() if r.returncode == 0 else f"failed: {r.stderr.strip()}"


with tempfile.TemporaryDirectory() as d:
    at = lambda name: os.path.join(d, name)
    for name, text in (("phrase", PHRASE + "\n"), ("password", "a password\n"), ("wrong", "another"), ("empty", "")):
        with open(at(name), "w") as f:
            f.write(text)
    password = ["--password-file", at("password")]
    for i in (0, 7):
        want = run("cast", "wallet", "address", "--mnemonic", PHRASE, "--mnemonic-index", str(i))
        check(f"account {i} of a phrase", run(TOOL, "key", "address", "--phrase-file", at("phrase"), "--index", str(i)) == want, want)
    ours = run(TOOL, "key", "new", at("ours"), *password)
    check("a new key", ours.startswith("0x") and len(ours) == 42, ours)
    check("only its owner can read it", stat.S_IMODE(os.stat(at("ours")).st_mode) == 0o600)
    check("no file is replaced", "exists already" in run(TOOL, "key", "new", at("ours"), *password))
    check("cast opens it", run("cast", "wallet", "address", "--keystore", at("ours"), "--password-file", at("password")).lower() == ours.lower())
    check("a wrong password does not", "wrong password" in run(TOOL, "key", "address", at("ours"), "--password-file", at("wrong")))
    check("without a terminal it does not wait", "no terminal" in run(TOOL, "key", "address", at("ours")))
    run("cast", "wallet", "import", "theirs", "--keystore-dir", d, "--mnemonic", PHRASE, "--unsafe-password", "a password")
    check("cast's keystore opens", run(TOOL, "key", "address", at("theirs"), *password) == run("cast", "wallet", "address", "--mnemonic", PHRASE), run(TOOL, "key", "address", at("theirs"), *password))

    typed = {"types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "chainId", "type": "uint256"}], "Mail": [{"name": "to", "type": "address"}, {"name": "n", "type": "uint256"}]}, "primaryType": "Mail", "domain": {"name": "T", "chainId": 1}, "message": {"to": ours, "n": "7"}}
    with open(at("typed.json"), "w") as f:
        json.dump(typed, f)
    signer = ["--keystore", at("ours"), *password]
    with_cast = ["--keystore", at("ours"), "--password-file", at("password")]
    check("a message", run(TOOL, "sign", "message", "hello", *signer) == run("cast", "wallet", "sign", "hello", *with_cast))
    check("typed data", run(TOOL, "sign", "typed", at("typed.json"), *signer) == run("cast", "wallet", "sign", "--data", "--from-file", at("typed.json"), *with_cast))
    h = "0x" + "ab" * 32
    check("a hash", run(TOOL, "sign", "hash", h, *signer) == run("cast", "wallet", "sign", "--no-hash", h, *with_cast))
    check("who signed", run(TOOL, "recover", "hello", run(TOOL, "sign", "message", "hello", *signer)) == ours)
    with open(at("tx.json"), "w") as f:
        json.dump({"chainId": "0x1", "nonce": "0x7", "gas": "0x5208", "maxFeePerGas": "0x77359400", "maxPriorityFeePerGas": "0x1", "to": ours, "value": "0x5", "data": "0x1234"}, f)
    raw = run(TOOL, "sign", "tx", at("tx.json"), *signer)
    decoded = run("cast", "decode-transaction", raw)
    check("a transaction", all(x in decoded.lower() for x in (ours.lower(), "0x1234")) and raw.startswith("0x02"), decoded)
    check("two keys are refused", "name one key" in run(TOOL, "sign", "message", "x", "--keystore", at("ours"), "--phrase-file", at("phrase")))
    with open(at("costly"), "w") as f:
        k = json.load(open(at("ours")))
        k["crypto"]["kdfparams"]["n"] = 2 ** 40
        json.dump(k, f)
    check("a file that asks for too much work is refused", "more work" in run(TOOL, "key", "address", at("costly"), *password))
sys.exit(1 if failed else 0)
