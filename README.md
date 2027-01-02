<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="Stiletto" height="96">
  </picture>
</h1>

Fast, zero-GC Ethereum security auditing and EVM Swissknife toolkit written in [Blood](https://github.com/anomalyco/blood). Built for transaction tracing, local RPC forking, bytecode and source analysis, decompiling, and stateful fuzzing.

One binary, for the command line and for AI agents over MCP. The interpreter, the curves and pairings, the fuzzer and the local node are all Blood; the only foreign code linked in is AWS-LC, which secures the connection to your node. An optional solver, z3, is a program of its own that you install and name.

> **Blood is pre-alpha, and neither Stiletto's cryptography nor Blood's own has been audited.** Use Stiletto to study contracts, and its `key` and `sign` only with keys made for tests. Scan findings are leads, and a fuzzer that finds nothing proves nothing.

## Build

You need [Blood](https://github.com/anomalyco/blood) 0.0.28 and Clang 16 or newer.

```sh
blood build stiletto.cli.main -o stiletto
```

Commands that read a chain take `--rpc URL`, or `ETH_RPC_URL` from the environment. `fuzz --solver` needs [z3](https://github.com/Z3Prover/z3), and `source` a build made by Foundry or solc; nothing else has to be installed.

## Use

A target is a contract address, `0x`-prefixed code, or a Foundry or Hardhat artifact.

```sh
# Where to read first: what each function moves, the kind of protocol, and the audit questions its code raises
stiletto map 0x83F20F44975D03b1b09e64809B757c47f942BEeA

# Functions, proxy kind, compiler and likely weaknesses, from bytecode alone
stiletto scan 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48

# A mined transaction's calls, logs, storage writes and revert reasons
stiletto trace 0xTX
stiletto trace 0xTX --steps 5000        # EIP-3155 lines

# A call from any account, without sending it
stiletto call 0xTOKEN 'balanceOf(address)(uint256)' 0xHOLDER
stiletto call 0xVAULT 'withdraw(uint256)' 1e18 --from 0xATTACKER --trace

# Sequences of calls that break an invariant, fail an assertion or take ether
stiletto fuzz out/VaultTest.sol/VaultTest.json --runs 50000
stiletto fuzz 0xVAULT --sig 'deposit()' --sig 'withdraw(uint256)'
stiletto fuzz 0xVAULT --sig 'withdraw(uint256)' --poc test/Vault.t.sol    # the failures as Foundry tests
stiletto fuzz out/VaultTest.sol/VaultTest.json --solver z3    # with z3, for values that chance does not find
stiletto fuzz out/VaultTest.sol/VaultTest.json --solver z3 --every-path    # then every path through each test

# A local chain on top of a real one, for cast, forge scripts and ethers
stiletto node --rpc URL --block 21000000
stiletto node --empty --fork amsterdam

# Deployed code as something like Solidity, or as Yul that compiles and does the same
stiletto decompile 0xVAULT
stiletto decompile 0xVAULT --yul --function 'withdraw(uint256)'
stiletto disasm 0xVAULT

# What the sources show and bytecode cannot, with file and line (after `forge build --ast`)
stiletto source out
stiletto source out --contract Vault --next ../next/out    # one contract, and how its storage moved in the next version

# A call with accounts or the block changed, in the JSON that eth_call takes
stiletto call 0xVAULT 'totalAssets()(uint256)' --overrides '{"0xTOKEN":{"stateDiff":{"0x..":"0x.."}}}'

# Foundry tests that fork chains, read the environment or run programs: each only as you allow
stiletto fuzz out/Fork.t.sol/ForkTest.json --chain mainnet=https://... --env API_KEY --ffi

# Keys in password-protected files, and signatures with them; nothing is sent
stiletto key new wallet.json
stiletto sign typed permit.json --keystore wallet.json

# A terminal browser for findings, functions and code, or for a trace
stiletto view 0xTARGET
```

`encode`, `decode`, `hash`, `recover`, `unit`, `address` and `merkle` work offline. `stiletto COMMAND --help` lists the options.

## With an agent

`stiletto mcp` is a Model Context Protocol server on stdio, with `map`, `scan`, `source`, `decompile`, `disassemble`, `trace`, `call`, `fuzz`, `encode`, `decode` and `hash`. In Claude Code, for the project you are in:

```sh
claude mcp add stiletto --env ETH_RPC_URL=https://... -- /path/to/stiletto mcp --solver z3
```

Leave out `--env` to work without a chain, and `--solver z3` without z3. Other clients take the same command and arguments in their settings. [`skills/stiletto/SKILL.md`](skills/stiletto/SKILL.md) tells an agent how to audit with these tools; link or copy its folder to where yours looks for skills.

No tool signs or sends anything, and none takes a node's URL or a program's name: whoever starts the server chooses those.

## The map

`stiletto map` walks each function and lists the calls it prepares, whether it sends ether, checks signatures, writes after a call and more. From that it picks, out of a bank of about 90 audit questions, those that the code gives reason to ask, each with its functions and byte offsets. The kind of protocol (vault, lending, dex, hook, bridge, governance, wallet, staking, nft, airdrop, rwa, upgradeable) comes from the functions it offers, and adds questions about the whole; `--as KIND` names one yourself. It follows proxies to their implementation.

It lists what it saw. Which contract a call goes to and with what amount is not known, and a caller check it does not recognise reads as none.

## What `source` looks for

`stiletto source` reads the syntax tree that solc leaves in a build, follows calls from each function that anyone can call, and gives file, line and the way there. Dependencies, tests and scripts are left out unless `--all` is given.

| About | Kinds |
| --- | --- |
| Reentrancy | `reentrancy`, `cross-function-reentrancy`, `read-only-reentrancy` |
| Who may call | `missing-access-check`, `open-initialiser`, `implementation-open`, `tx-origin` |
| Arithmetic | `divide-before-multiply`, `rounding-differs`, `narrowing-cast`, `unchecked-math`, `rate-without-accrual` |
| Calls and ether | `unchecked-call`, `unchecked-transfer`, `unbounded-loop`, `value-in-loop`, `value-in-multicall` |
| Signatures and hashes | `zero-signer`, `signature-replay`, `packed-hash` |
| Values from outside | `stale-oracle`, `weak-randomness` |
| Storage | `shadowed-variable`, `missing-gap`, `never-written`, `never-read`, `unused-variable`, `silent-change` |
| The next version, with `--next` | `layout-moved`, `layout-retyped`, `layout-changed` |

With `--contract NAME` it also shows what each function of that contract reads, writes and calls, and where its variables lie in storage. Each finding is a place to read: whether it matters there is for you to say, and silence does not mean that a function is protected.

## What the fuzzer reports

| Kind | Meaning |
| --- | --- |
| `property` | A function named `invariant*`, `echidna_*`, `property_*` or `prop_*` returned `false` or reverted |
| `assertion` | `assert` failed, or the target ran `INVALID` |
| `profit` | The callers own more ether together than they began with |
| `selfdestruct` | An ordinary caller made the contract run SELFDESTRUCT: its ether goes, and before Cancun its code |

Each comes with the shortest sequence of calls it could find. The fuzzer learns the values that comparisons look for, keeps sequences that reach new branches, and goes back to the starting state by undoing writes, never by copying it.

`--poc FILE` writes them as one Solidity file with a test for each, which `forge test` passes only while the fault shows. The file needs no library and no changes: a contract on a chain is forked at the block that was fuzzed, from the node in `ETH_RPC_URL` (the file never holds the URL), and an artifact's code is in the file. It never replaces a file that exists. What such a test does not prove:

- That an attacker can afford it. Each sender is given 2^90 wei and pays nothing for gas, as in the fuzzer.
- That a `selfdestruct` removes the contract. The test shows that the opcode runs in the contract's name, in a call that succeeds. Since Cancun only the ether goes, unless the contract is as new as the transaction.
- That `INVALID` was reached, beyond doubt: Foundry shows a contract's caller only that a call burned all its gas, 10 million and then 20 million.
- Anything that depends on `block.basefee`, which Foundry sets to 0 in isolated calls, or on the hashes of blocks that exist only in the test.

`--solver z3` helps where chance does not get, as with `x * 3 + 7 == 0xdeadbeefcafe`. When 1,000 sequences in a row reach nothing new, and again at the end, Stiletto runs the kept sequences with a symbolic shadow beside the interpreter and asks [z3](https://github.com/Z3Prover/z3) for arguments, payments and waiting times that turn a branch or an assertion the other way. What z3 answers is only one more sequence to try: a failure is reported when the concrete run shows it, never on z3's word. Know its limits:

- It proves nothing. Questions without an answer, and no failures, say nothing about safety. `--every-path`, below, says more.
- It spends up to 60 seconds more, and since z3 is stopped by the clock, the same seed may not give the same run.
- It changes numbers, addresses and bytes. The length of `bytes` and lists, text, the caller and the order of calls stay with chance.
- It does not know balances, gas, what a fork stores under other keys, or what to hash for a wanted hash. Where a run depends on those, on `EXP`, on a precompile or on a place in memory, it keeps the value the run had.
- `stiletto mcp --solver z3` gives it to an agent's `fuzz` too. An agent cannot name the program.

`--every-path` goes further, for artifacts: after fuzzing, it runs one call of each function or test down every path, asking z3 at each turn whether other arguments go the other way. For a function it then says either that all its paths were tried and none fails, or what it could not follow: a place in memory, a power, a call target, a payment, a balance or the gas left that depends on the arguments, a precompile, a hash of unknown origin, a loop with too many ways. Read "all tried" for what it is:

- One call, from the state after the constructor or `setUp()`, by the first sender, in the next block. Not sequences of calls, and not the state on a chain.
- `bytes` of 0 and 64 bytes, lists of 0 and 2 items and empty text, which it names where they matter. A fault at another length is not seen.
- Failed assertions and tests, broken properties and `selfdestruct`. Not ether gained by callers, nor anything that no assertion says.
- That no two things hash to the same word, that z3 is right when it says that a path is impossible, and that Stiletto puts the question right. Each path that is possible is run and judged by the interpreter.
- 2,000 paths and 30 seconds for each function; what does not fit is reported as not all.

An artifact that inherits from forge-std's `Test` runs as Foundry runs it: each `test*` function alone after `setUp()`, and for `invariant*` the contracts it targets, or all it made, in sequences. Libraries are deployed and linked from the artifacts beside it. About 50 common cheatcodes and every `vm.assert*` work: blocks, balances, storage, pranks, expected reverts and events, mocks, snapshots, signatures, recorded logs and `getCode`. Forks (`createSelectFork`, `selectFork`, `rollFork`, `makePersistent`), `env*` and `ffi` work for what the command line allows: a test is often somebody else's code, so a chain needs `--chain NAME=URL`, a variable `--env NAME` and programs `--ffi`; they find only `PATH`, `HOME`, `TMPDIR` and `LANG` in their environment. Over MCP none of these is allowed. When a call turns to a fork and then fails, Stiletto takes back what it wrote there, and forge 1.8.4 does not. Files are not there. A test that needs a missing one is listed as not tested, never as passed. On one real project all 343 verdicts are Foundry's.

## Layout

| Package | What it does |
| --- | --- |
| [`stiletto-codec`](pkg/stiletto-codec) | ABI with a strict decoder, RLP transactions, Keccak, EIP-191 and EIP-712, state and transaction roots |
| [`stiletto-crypto`](pkg/stiletto-crypto) | secp256k1, P-256, BN254, BLS12-381, KZG proofs, modexp, OpenZeppelin Merkle proofs, BIP-39 accounts, keystore files |
| [`stiletto-evm`](pkg/stiletto-evm) | Interpreter from Paris to Amsterdam, tracers, snapshots, fuzzer, symbolic shadow |
| [`stiletto-fork`](pkg/stiletto-fork) | Lazy state over JSON-RPC, SQLite cache, replay of mined transactions, rollup fees, state overrides, local node |
| [`stiletto-bytecode`](pkg/stiletto-bytecode) | Disassembler, function finder, map, risk scanner, decompiler to Yul and a Solidity-like form |
| [`stiletto-source`](pkg/stiletto-source) | Contracts from solc's syntax tree: control flow, what functions read and write, detectors, storage layout |
| [`stiletto-mcp`](pkg/stiletto-mcp) | The tools, their JSON, and the MCP server |
| [`stiletto-cli`](apps/stiletto-cli) | The `stiletto` program |

Three choices shape the interpreter:

- **State is an effect.** Running code `needs { StateAccess }`, a service with three reads: an account, a storage slot and a block hash. A fourth function is for test contracts alone, and reaches the chains, programs and variables that the command line allows. An empty chain and a remote one are two layers of it, and the code between is the same. What execution changes stays in a journal, so a layer never writes. The codec, crypto, bytecode, source and EVM packages declare `caps: []`, and the compiler refuses them files, sockets and clocks.
- **The solver is an effect too.** The fuzzer `needs { Solver }`, a service that takes a question as text and gives text back. The package that starts z3 is not the one that writes the questions, which hold only numbers and names made by Stiletto.
- **Watching is a type parameter.** Tracers and the fuzzer's coverage implement `Probe`, and the interpreter is compiled once for each. A run that watches nothing pays nothing for it.

A fork rehearses a transaction on what it knows, notes every account and slot it had to guess, asks for all of them in batches, and repeats until nothing is missing; blocks from Amsterdam on list what they touched, so there one request is enough. Then it runs the transaction for real. Reads are kept by block hash in `~/.cache/stiletto/reads.db`, except those of development nodes, which change state without making a block.

## Checks

```sh
blood test                  # every package
tests/e2e/run.sh            # against Foundry's anvil, transaction by transaction; `run.sh prague` for other rules
python3 tests/e2e/mcp.py    # the MCP server, as a client sees it
python3 tests/e2e/hostile.py    # nodes that reorganise, limit and lie
python3 tests/e2e/node.py    # the local node and anvil: overrides, earlier blocks, signatures, roots, dumps
python3 tests/e2e/keys.py    # keystores and signatures, with cast
python3 tests/e2e/forks.py    # forks, ffi and the environment in tests, allowed and refused
python3 tests/e2e/decompile.py    # code against its own decompiled Yul, compiled again, call by call
python3 tests/e2e/source.py    # each detector of `source`, on contracts with the fault and close ones without
python3 tests/e2e/foundry.py    # Foundry-style tests, with the verdicts of forge
python3 tests/e2e/solver.py    # --solver, on contracts whose faults chance misses; needs z3
python3 tests/e2e/every.py    # --every-path: sound functions, and planted faults that it must find or admit to miss; needs z3
python3 tests/e2e/poc.py    # the tests that --poc writes, under forge, on contracts with the faults and without
```

The official execution tests are run by `blood build stiletto.eest.main -o eest`, then `./eest PATH` on the `state_tests` folder of a [release](https://github.com/ethereum/execution-specs/releases). Of `tests@v21.0.3`, all 65,041 cases from Paris to Amsterdam pass, each by gas, status, logs and the whole state after it; 4 are skipped, because the block's gas limit is the local node's to check, and so are the 18,514 cases for rules before Paris, which Stiletto does not have. The release's block tests are not run.

CI runs all of this on every pull request and on `main`, which takes only what has passed.

`run.sh` needs `anvil`, `cast` and `solc`. It sends 26 transactions that cover precompiles, refunds, creation, destruction, transient storage, EIP-7702 and EIP-7623 to anvil and to Stiletto's node. Gas, status, logs, storage and balances must agree, and so must a replay of each with `stiletto trace`. anvil 1.8.4 does not have Amsterdam's gas prices, so those rules were checked against live blocks of Sepolia and Hoodi instead: gas, logs, and every balance and slot their access lists give.

## Limits

- A contract can be created where there is storage but no code or nonce, which EIP-7610 forbids: nodes do not say whether an account has storage.
- The state root of the local node's blocks is right for empty chains. On a forked chain it is zero, since most of the state is not here. A block's hash is its own in both, and not that of a header.
- `trace` charges what rollups charge: the data and operator fees of the OP Stack since its Ecotone upgrade, with the ether that deposits bring, and the gas that Arbitrum takes for data, which it reads from the receipts. On Arbitrum, `block.number` is Ethereum's and `arbBlockNumber()` works; its other built-in contracts, Stylus programs and retryable tickets do not. The local node charges them too, with the prices of the block it forked, and `call` says in `dataFee` or `l1Gas` what a transaction would pay. `fuzz` does not. `call` against a local node that forked Arbitrum sees `arbBlockNumber()` one too high.
- Amsterdam's rules apply to every block that carries an access list, whatever its chain. Other blocks of chains besides mainnet, Sepolia, Holesky and Hoodi run under Osaka's. `--fork NAME` overrides this, and tries a contract under rules its chain does not have yet.
- The local node answers programs on this computer, not web pages: requests with a web `Origin`, or a `Host` other than 127.0.0.1 or localhost, get 403. One call may use 200 million gas at most.
- The local node keeps the state after each of its blocks in memory. It signs for its own accounts, whose keys are public unless `--phrase-file` gives others; any other account can send, and cannot sign.
- Keys are read from files and never from the command line. Nothing here has been audited: use `key` and `sign` for tests.
- The Solidity-like form of `decompile` is a best guess for reading, and its header says what it assumes. `--yul` is the form to rely on: it is tested by running it against the original, and differs in gas, in what code sees when it looks at itself, and at the depth where very deep recursion ends. It was compiled with solc 0.8.30 only. For a proxy, give the implementation's address.
- `source` reports leads. A setter without a comparable sibling, and calls to trusted stored contracts, are not reported; names such as `nonReentrant` and `onlyOwner` are believed; assembly is summarised.
- The scanner recognises a reentrancy lock only when a path tests a fixed slot, reverts if it is taken, and takes it, all before the call: the guards of OpenZeppelin, Solmate, Solady and Vyper, transient ones included, and flags packed with other variables. Writes to mappings and to items of arrays in between do not hide it, as long as the code checks the index. Locks whose slot is hashed in free memory, locks under a `delegatecall`, and some in functions too large to follow closely still give `write-after-call`.
- A lock silences `write-after-call` for the path that takes it and says nothing of other functions, which can be entered during the call if they do not test the same lock, or of contracts that read a half-done state.
- The scanner says so when it could not follow all of a contract. It reads the selector tables of Vyper 0.3.10 and 0.4, but not what Vyper keeps in memory: a `raw_call` to an address from the call data is not reported as such.

## Credits

The elliptic curves, pairings, hashes and precompiles, RLP, and the interpreter's design come from [Beth](https://github.com/rade-nugroho/beth), an Ethereum execution client in Blood that passes the official execution-spec tests. They are copied rather than fetched because Blood only fetches packages whose names have no hyphen.

MIT, see [LICENSE](LICENSE).
