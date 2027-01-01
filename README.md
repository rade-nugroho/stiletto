# Stiletto

Fast, zero-GC Ethereum security auditing and EVM Swissknife toolkit written in [Blood](https://github.com/anomalyco/blood). Built for transaction tracing, local RPC forking, bytecode analysis, and stateful fuzzing.

One binary, for the command line and for AI agents over MCP. The interpreter, the curves and pairings, the fuzzer and the local node are all Blood; the only foreign code is AWS-LC, which secures the connection to your node.

> **Blood is pre-alpha, and neither Stiletto's cryptography nor Blood's own has been audited.** Use Stiletto to study contracts, not to hold keys. Scan findings are leads, and a fuzzer that finds nothing proves nothing.

## Build

You need [Blood](https://github.com/anomalyco/blood) 0.0.28 and Clang 16 or newer.

```sh
blood build stiletto.cli.main -o stiletto
```

Commands that read a chain take `--rpc URL`, or `ETH_RPC_URL` from the environment.

## Use

A target is a contract address, `0x`-prefixed code, or a Foundry or Hardhat artifact.

```sh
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

# A local chain on top of a real one, for cast, forge scripts and ethers
stiletto node --rpc URL --block 21000000
stiletto node --empty --fork amsterdam

# A terminal browser for findings, functions and code, or for a trace
stiletto view 0xTARGET
```

`encode`, `decode`, `hash`, `recover`, `unit`, `address` and `merkle` work offline. `stiletto COMMAND --help` lists the options.

For an agent, `stiletto mcp` is a Model Context Protocol server on stdio, and [`skills/stiletto/SKILL.md`](skills/stiletto/SKILL.md) tells it how to audit with these tools.

## What the fuzzer reports

| Kind | Meaning |
| --- | --- |
| `property` | A function named `invariant*`, `echidna_*`, `property_*` or `prop_*` returned `false` or reverted |
| `assertion` | `assert` failed, or the target ran `INVALID` |
| `profit` | The callers own more ether together than they began with |
| `selfdestruct` | An ordinary caller destroyed the contract |

Each comes with the shortest sequence of calls it could find. The fuzzer learns the values that comparisons look for, keeps sequences that reach new branches, and goes back to the starting state by undoing writes, never by copying it.

Foundry cheatcodes are not implemented. Stiletto warns when a contract calls them, because assertions made through them pass silently.

## Layout

| Package | What it does |
| --- | --- |
| [`stiletto-codec`](pkg/stiletto-codec) | ABI with a strict decoder, RLP transactions, Keccak, EIP-191 and EIP-712 |
| [`stiletto-crypto`](pkg/stiletto-crypto) | secp256k1, P-256, BN254, BLS12-381, KZG proofs, modexp, OpenZeppelin Merkle proofs |
| [`stiletto-evm`](pkg/stiletto-evm) | Interpreter from Paris to Amsterdam, tracers, snapshots, fuzzer |
| [`stiletto-fork`](pkg/stiletto-fork) | Lazy state over JSON-RPC, SQLite cache, replay of mined transactions, local node |
| [`stiletto-bytecode`](pkg/stiletto-bytecode) | Disassembler, function finder, risk scanner |
| [`stiletto-mcp`](pkg/stiletto-mcp) | The tools, their JSON, and the MCP server |
| [`stiletto-cli`](apps/stiletto-cli) | The `stiletto` program |

Two choices shape the interpreter:

- **State is an effect.** Running code `needs { StateAccess }`, a service with three reads: an account, a storage slot and a block hash. An empty chain and a remote one are two layers of it, and the code between is the same. What execution changes stays in a journal, so a layer never writes. The codec, crypto, bytecode and EVM packages declare `caps: []`, and the compiler refuses them files, sockets and clocks.
- **Watching is a type parameter.** Tracers and the fuzzer's coverage implement `Probe`, and the interpreter is compiled once for each. A run that watches nothing pays nothing for it.

A fork rehearses a transaction on what it knows, notes every account and slot it had to guess, asks for all of them in batches, and repeats until nothing is missing; blocks from Amsterdam on list what they touched, so there one request is enough. Then it runs the transaction for real. Reads are kept by block hash in `~/.cache/stiletto/reads.db`, except those of development nodes, which change state without making a block.

## Checks

```sh
blood test                  # every package
tests/e2e/run.sh            # against Foundry's anvil, transaction by transaction; `run.sh prague` for other rules
python3 tests/e2e/mcp.py    # the MCP server, as a client sees it
python3 tests/e2e/hostile.py    # nodes that reorganise, limit and lie
```

`run.sh` needs `anvil`, `cast` and `solc`. It sends 26 transactions that cover precompiles, refunds, creation, destruction, transient storage, EIP-7702 and EIP-7623 to anvil and to Stiletto's node. Gas, status, logs, storage and balances must agree, and so must a replay of each with `stiletto trace`. anvil 1.8.4 does not have Amsterdam's gas prices, so those rules were checked against live blocks of Sepolia and Hoodi instead: gas, logs, and every balance and slot their access lists give.

## Limits

- State roots are not computed, so the local node's blocks carry zero roots and a hash of its own.
- Rollup fee rules and Foundry cheatcodes are missing. A rollup's deposit transactions run without fees.
- Amsterdam's rules apply to every block that carries an access list, whatever its chain. Other blocks of chains besides mainnet, Sepolia, Holesky and Hoodi run under Osaka's. `--fork NAME` overrides this, and tries a contract under rules its chain does not have yet.
- The local node answers programs on this computer, not web pages: requests with a web `Origin`, or a `Host` other than 127.0.0.1 or localhost, get 403. One call may use 200 million gas at most.
- The local node keeps state for its newest block only, takes no state overrides, and signs nothing: its accounts can send, but sign permits with a wallet in your script.
- The scanner recognises a reentrancy lock only when a path tests a fixed slot, reverts if it is taken, and takes it, all before the call: the guards of OpenZeppelin, Solmate and Solady, transient ones included, and flags packed with other variables. Locks whose slot is worked out with Keccak while running, locks under a `delegatecall`, and many in code compiled via IR without the optimizer still give `write-after-call`. So does a write to an array between taking the lock and the call.
- A lock silences `write-after-call` for the path that takes it and says nothing of other functions, which can be entered during the call if they do not test the same lock, or of contracts that read a half-done state.
- The scanner says so when it could not follow all of a contract, as with the jump tables that recent Vyper versions make.

## Credits

The elliptic curves, pairings, hashes and precompiles, RLP, and the interpreter's design come from [Beth](https://github.com/rade-nugroho/beth), an Ethereum execution client in Blood that passes the official execution-spec tests. They are copied rather than fetched because Blood only fetches packages whose names have no hyphen.

MIT, see [LICENSE](LICENSE).
