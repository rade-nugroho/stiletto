#!/bin/sh
# Compares Stiletto with Foundry's anvil, transaction by transaction. Needs anvil, cast, solc and a built ./stiletto.
#   1. Sends each transaction to anvil, runs it again with `stiletto trace`, and compares gas and outcome.
#   2. Sends the same transactions to `stiletto node` and compares receipts, logs and the final storage.
#
# tests/e2e/run.sh [HARDFORK] [FIRST PORT]: osaka unless named; two runs need ports of their own.
set -u
hardfork=${1:-osaka}
port=${2:-18545}
cd "$(dirname "$0")/../.." || exit 1
here=tests/e2e
work=$(mktemp -d) || exit 1
HOME_CACHE=$work/cache
export XDG_CACHE_HOME="$HOME_CACHE"
unset ETH_RPC_URL
key=0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80
me=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266
a=http://127.0.0.1:$((port + 0))
s=http://127.0.0.1:$((port + 1))
failed=0
checks=0

anvil --port $((port + 0)) --hardfork $hardfork --silent & anvil_pid=$!
./stiletto node --fork $hardfork --port $((port + 1)) 2>"$work/node.log" & node_pid=$!
trap 'kill $anvil_pid $node_pid 2>/dev/null; rm -rf "$work"' EXIT
for url in $a $s; do
    i=0
    until cast chain-id --rpc-url $url >/dev/null 2>&1; do
        i=$((i + 1)); [ $i -gt 50 ] && { echo "no answer from $url"; exit 1; }
        sleep 0.2
    done
done

# anvil gives the first block the genesis fee; by EIP-1559 it is an eighth lower after an empty block.
cast rpc --rpc-url $a anvil_setNextBlockBaseFeePerGas 875000000 >/dev/null

check() { # name ours theirs
    checks=$((checks + 1))
    if [ "$2" != "$3" ]; then failed=$((failed + 1)); echo "FAIL $1"; echo "  stiletto: $2"; echo "  anvil:    $3"; fi
}

solc --bin --optimize --evm-version prague "$here/Exercise.sol" -o "$work" >/dev/null 2>&1 || { echo "solc failed"; exit 1; }
code=0x$(cat "$work/Exercise.bin")

# The parts of a receipt that must agree.
fields() { python3 -c '
import json,sys
r=json.load(sys.stdin)
print(json.dumps([r["status"],int(r["gasUsed"],16),r["contractAddress"] and r["contractAddress"].lower(),r["logsBloom"],[[l["address"].lower(),l["topics"],l["data"]] for l in r["logs"]]]))'; }

nonce=0
# Signs once and sends the same bytes to both chains.
send() { # name, then cast mktx arguments
    name=$1; shift
    raw=$(cast mktx --private-key $key --chain 31337 --nonce $nonce --gas-price 3gwei --priority-gas-price 0 "$@" 2>&1) || { echo "cannot sign $name: $raw"; exit 1; }
    nonce=$((nonce + 1))
    cast rpc --rpc-url $a eth_sendRawTransaction "$raw" >"$work/hash.a" 2>&1
    cast rpc --rpc-url $s eth_sendRawTransaction "$raw" >"$work/hash.s" 2>&1
    hash=$(tr -d '"' <"$work/hash.a")
    check "$name: hash" "$(tr -d '"' <"$work/hash.s")" "$hash"
    theirs=$(cast rpc --rpc-url $a eth_getTransactionReceipt "$hash" | fields)
    check "$name: receipt" "$(cast rpc --rpc-url $s eth_getTransactionReceipt "$hash" | fields)" "$theirs"
    traced=$(./stiletto trace "$hash" --rpc $a --fork $hardfork 2>&1 | tail -1)
    case $traced in *", as on the chain") checks=$((checks + 1)) ;; *) failed=$((failed + 1)); echo "FAIL $name: trace: $traced" ;; esac
}

send deploy --gas-limit 16000000 --create "$code"
to=$(cast compute-address $me --nonce 0 | awk '{print $NF}')
g="--gas-limit 15000000"
send fund $g --value 1ether $to
send store $g $to 'store(uint256)' 12
send clear $g $to 'clear(uint256)' 9
send dirty $g $to 'dirty()'
send logs $g $to 'logs(bytes)' 0x00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff0011
send create $g --value 5 $to 'create(uint256)' 41
send swallow $g $to 'swallow()'
send delegated $g $to 'delegated()'
send readOnly $g $to 'readOnly()'
send killChild $g $to 'killChild()'
send create2 $g $to 'create2(bytes32)' 0x0000000000000000000000000000000000000000000000000000000000000007
send collide $g $to 'collide(bytes32)' 0x0000000000000000000000000000000000000000000000000000000000000008
send shortLived $g --value 3 $to 'shortLived()'
send transient $g $to 'transient_(uint256)' 40
send math $g $to 'math(uint256,uint256)' 0xfedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210 0x8000000000000000000000000000000000000000000000000000000000012345
send precompiles $g $to 'precompiles(bytes32,uint8,bytes32,bytes32)' 0x456e9aea5e197a1f1af7a3e85a3212fa4049a3ba34c2289b4c860fc0b0c64ef3 28 0x9242685bf161793cc25603c231bc2f568eb630ea16aa137d2664ac8038825608 0x4f8ae3bd7535248d0bd448298cc2e2071e56992d0774dc340c368ae950852ada
send env $g --value 9 $to 'env()'
send deep $g $to 'deep(uint256)' 30
send memory $g $to 'memory_(uint256)' 100000
send revertAfterWrites $g $to 'revertAfterWrites()'
send outOfGas --gas-limit 200000 $to 'outOfGas()'
send accessList $g --access-list "[{\"address\":\"$to\",\"storageKeys\":[\"0x0000000000000000000000000000000000000000000000000000000000000001\"]}]" $to 'store(uint256)' 2
send legacy --legacy $g $to 'store(uint256)' 3
send calldataFloor $g $to 'logs(bytes)' 0x$(head -c 6000 /dev/zero | tr '\0' 'f')
# An account may delegate to code and be called through it (EIP-7702).
auth=$(cast wallet sign-auth $to --private-key $key --chain 31337 --nonce $((nonce + 1)) --rpc-url $a)
send delegation $g --auth "$auth" $me 'store(uint256)' 2

for slot in 0 1 2 99; do check "slot $slot" "$(cast storage --rpc-url $s $to $slot)" "$(cast storage --rpc-url $a $to $slot)"; done
check "first block" "$(cast block 0 -f baseFeePerGas --rpc-url $s)" "$(cast block 0 -f baseFeePerGas --rpc-url $a)"
check "base fee" "$(cast base-fee --rpc-url $s)" "$(cast base-fee --rpc-url $a)"
check "own balance" "$(cast balance --rpc-url $s $me)" "$(cast balance --rpc-url $a $me)"
check "contract balance" "$(cast balance --rpc-url $s $to)" "$(cast balance --rpc-url $a $to)"
check "estimate" "$(cast estimate --rpc-url $s --from $me $to 'store(uint256)' 30)" "$(cast estimate --rpc-url $a --from $me $to 'store(uint256)' 30)"
check "call" "$(cast call --rpc-url $s $to 'slots(uint256)(uint256)' 1)" "$(cast call --rpc-url $a $to 'slots(uint256)(uint256)' 1)"
check "simulated call" "$(./stiletto call $to 'slots(uint256)(uint256)' 1 --rpc $a)" "[\"$(cast call --rpc-url $a $to 'slots(uint256)(uint256)' 1)\"]"

# Logs by address, by lists and by later topics; and answers that must not be guessed.
seen=$(cast keccak 'Seen(address,uint256,bytes)')
logs() { cast rpc --rpc-url "$1" eth_getLogs "$2" | python3 -c '
import json,sys
print([(l["blockNumber"],l["transactionHash"],l["topics"],l["data"]) for l in json.load(sys.stdin)])'; }
n32=0x0000000000000000000000000000000000000000000000000000000000000022
for filter in "{\"fromBlock\":\"0x0\",\"address\":\"$to\"}" "{\"fromBlock\":\"0x0\",\"address\":[\"$me\",\"$to\"],\"topics\":[[\"$seen\"],null,\"$n32\"]}" \
    "{\"fromBlock\":\"0x0\",\"topics\":[\"$n32\"]}" "{\"fromBlock\":\"0x2\",\"toBlock\":\"0x6\"}"; do
    check "logs $filter" "$(logs $s "$filter")" "$(logs $a "$filter")"
done
pick='import json,sys; t=json.load(sys.stdin); print([(k,t.get(k)) for k in ("type","from","to","nonce","input","value","yParity","r","s","authorizationList","accessList")])'
check "delegation as the node gives it" "$(cast rpc --rpc-url $s eth_getTransactionByHash "$hash" | python3 -c "$pick")" "$(cast rpc --rpc-url $a eth_getTransactionByHash "$hash" | python3 -c "$pick")"
check "a block to come" "$(cast rpc --rpc-url $s eth_getBlockByNumber 0xffff false)" "null"
refused() { cast rpc --rpc-url $s "$@" 2>&1 | grep -c "error code"; }
check "overrides it does not know are refused" "$(refused eth_call "{\"to\":\"$to\"}" latest "{\"$to\":{\"balanse\":\"0x1\"}}")" "1"
check "state to come is refused" "$(refused eth_call "{\"to\":\"$to\"}" 0xffff)" "1"
check "other tracers are refused" "$(refused debug_traceTransaction "$hash" '{"tracer":"prestateTracer"}')" "1"
check "time does not run out" "$(refused evm_setNextBlockTimestamp 0xffffffffffffffff)$(refused evm_increaseTime 0xffffffffffffffff)" "11"
check "a fee below the base fee" "$(refused eth_sendTransaction "{\"from\":\"$me\",\"to\":\"$to\",\"gas\":\"0x10000\",\"gasPrice\":\"0x1\"}")" "1"
check "an unknown block hash" "$(cast rpc --rpc-url $s eth_getBlockByHash 0x$(printf 'de%.0s' $(seq 32)) false)" "null"
check "the first block by its hash" "$(cast rpc --rpc-url $s eth_getBlockByHash "$(cast block 0 -f hash --rpc-url $s)" false | python3 -c 'import json,sys;print(json.load(sys.stdin)["number"])')" "0x0"
# GASPRICE PUSH0 MSTORE PUSH1 32 PUSH0 RETURN, as init code.
price="{\"from\":\"$me\",\"data\":\"0x3a5f5260205ff3\",\"gasPrice\":\"0xb2d05e00\"}"
check "the gas price a call sees" "$(cast rpc --rpc-url $s eth_call "$price" latest)" "$(cast rpc --rpc-url $a eth_call "$price" latest)"
apart=
for url in $a $s; do
    from=$(cast block latest -f timestamp --rpc-url $url)
    cast rpc --rpc-url $url anvil_mine 0xa 0xe10 >/dev/null
    apart="$apart $((($(cast block latest -f timestamp --rpc-url $url) - from) / 3600))"
done
check "blocks an hour apart" "${apart##* }" "$(echo $apart | cut -d' ' -f1)"
check "time does not go back" "$(refused evm_setNextBlockTimestamp 5)" "1"

# A development node changes state without a block, which no cached read may hide.
slot() { ./stiletto call $to 'counter()(uint256)' --rpc $a; }
slot >/dev/null
cast rpc --rpc-url $a anvil_setStorageAt $to 0x1 0x000000000000000000000000000000000000000000000000000000000000002a >/dev/null
check "no stale read" "$(slot)" '["42"]'

# A node forked from anvil sees its state, changes its own copy, and takes changes back.
./stiletto node --fork $hardfork --rpc $a --port $((port + 2)) 2>/dev/null & fork_pid=$!
trap 'kill $anvil_pid $node_pid $fork_pid 2>/dev/null; rm -rf "$work"' EXIT
f=http://127.0.0.1:$((port + 2))
i=0; until cast chain-id --rpc-url $f >/dev/null 2>&1; do i=$((i + 1)); [ $i -gt 50 ] && { echo "no fork"; exit 1; }; sleep 0.2; done
check "fork reads" "$(cast storage --rpc-url $f $to 1)" "$(cast storage --rpc-url $a $to 1)"
before=$(cast storage --rpc-url $a $to 0)
snap=$(cast rpc --rpc-url $f evm_snapshot | tr -d '"')
cast send --rpc-url $f --unlocked --from 0x00000000000000000000000000000000000000aa --gas-limit 100000 --gas-price 0 $to 'logs(bytes)' 0x01 >/dev/null 2>&1
cast rpc --rpc-url $f anvil_setBalance 0x00000000000000000000000000000000000000aa 0xde0b6b3a7640000 >/dev/null
ran=$(cast send --json --rpc-url $f --unlocked --from 0x00000000000000000000000000000000000000aa $to 'dirty()' | python3 -c 'import json,sys;print(json.load(sys.stdin)["status"])')
check "fork: any account sends" "$ran" "0x1"
check "fork: its own state changes" "$(cast call --rpc-url $f $to 'slots(uint256)(uint256)' 0)" "7"
cast rpc --rpc-url $f evm_revert "$snap" >/dev/null
check "fork: snapshot taken back" "$(cast storage --rpc-url $f $to 0)" "$before"
check "fork: remote untouched" "$(cast storage --rpc-url $a $to 0)" "$before"
check "fork: balance taken back" "$(cast balance --rpc-url $f 0x00000000000000000000000000000000000000aa)" "0"

# Logs from before the fork and after it, in one answer.
cast rpc --rpc-url $f eth_sendTransaction "{\"from\":\"$me\",\"to\":\"$to\",\"data\":\"$(cast calldata 'logs(bytes)' 0x01)\"}" >/dev/null
count() { cast rpc --rpc-url "$1" eth_getLogs "{\"fromBlock\":\"0x0\",\"address\":\"$to\"}" | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))'; }
check "fork: logs of both chains" "$(count $f)" "$(($(count $a) + 2))"

# Web pages must not reach the node, and no single request may hold it up.
code_for() { curl -s -m 20 -o /dev/null -w '%{http_code}' $s -H "$1" -d '{"jsonrpc":"2.0","id":1,"method":"evm_mine","params":[]}'; }
height=$(cast block-number --rpc-url $s)
check "a web page is refused" "$(code_for 'Origin: https://evil.example')" "403"
check "a name pointed at this computer is refused" "$(code_for 'Host: evil.example')" "403"
check "neither mined a block" "$(cast block-number --rpc-url $s)" "$height"
spin=0x00000000000000000000000000000000005b6000
cast rpc --rpc-url $s anvil_setCode $spin 0x5b600056 >/dev/null
check "an endless call ends" "$(curl -s -m 20 $s -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_call\",\"params\":[{\"to\":\"$spin\",\"gas\":\"0xffffffffffffffff\"},\"latest\"]}" | grep -c 'execution failed')" "1"
check "a transaction above the block's gas is refused" "$(cast rpc --rpc-url $s eth_sendTransaction "{\"from\":\"$me\",\"to\":\"$spin\",\"gas\":\"0xffffffffff\"}" 2>&1 | grep -c 'refused')" "1"

# When the remote node fails in the middle of a transaction, nothing of it stays.
python3 "$here/flaky.py" $a $((port + 3)) "$work/broken" & flaky_pid=$!
sleep 1
./stiletto node --fork $hardfork --rpc http://127.0.0.1:$((port + 3)) --port $((port + 4)) 2>/dev/null & weak_pid=$!
trap 'kill $anvil_pid $node_pid $fork_pid $flaky_pid $weak_pid 2>/dev/null; rm -rf "$work"' EXIT
w=http://127.0.0.1:$((port + 4))
i=0; until cast chain-id --rpc-url $w >/dev/null 2>&1; do i=$((i + 1)); [ $i -gt 50 ] && { echo "no weak fork"; exit 1; }; sleep 0.2; done
who() { echo "$(cast nonce --rpc-url $w $me) $(cast balance --rpc-url $w $me) $(cast block-number --rpc-url $w)"; }
before=$(who)
touch "$work/broken"
ask="{\"from\":\"$me\",\"to\":\"$to\",\"gas\":\"0xe00000\",\"data\":\"$(cast calldata 'store(uint256)' 50)\"}"
check "failing remote: the error is passed on" "$(cast rpc --rpc-url $w eth_sendTransaction "$ask" 2>&1 | grep -c 'out of order')" "1"
check "failing remote: nothing stays" "$(who)" "$before"
rm "$work/broken"
cast rpc --rpc-url $w eth_sendTransaction "$ask" >/dev/null
check "failing remote: works again" "$(cast call --rpc-url $w $to 'slots(uint256)(uint256)' 49)" "50"

# Amsterdam, which anvil cannot be compared with: its two kinds of gas must be estimated so that transactions succeed.
./stiletto node --empty --fork amsterdam --port $((port + 5)) 2>/dev/null & new_pid=$!
trap 'kill $anvil_pid $node_pid $fork_pid $flaky_pid $weak_pid $new_pid 2>/dev/null; rm -rf "$work"' EXIT
v=http://127.0.0.1:$((port + 5))
i=0; until cast chain-id --rpc-url $v >/dev/null 2>&1; do i=$((i + 1)); [ $i -gt 50 ] && { echo "no Amsterdam node"; exit 1; }; sleep 0.2; done
field() { python3 -c "import json,sys;print(json.load(sys.stdin)['$1'])"; }
made=$(cast send --json --rpc-url $v --private-key $key --create "$code")
check "amsterdam: deployment by estimate" "$(echo "$made" | field status)" "0x1"
at=$(echo "$made" | field contractAddress)
check "amsterdam: new state by estimate" "$(cast send --json --rpc-url $v --private-key $key $at 'store(uint256)' 60 | field status)" "0x1"
check "amsterdam: transfer to a new account" "$(cast send --json --rpc-url $v --private-key $key --value 5 0x00000000000000000000000000000000000abcde | python3 -c 'import json,sys;r=json.load(sys.stdin);print(r["status"],int(r["gasUsed"],16),len(r["logs"]))')" "0x1 204600 1"
tx=$(cast send --json --rpc-url $v --private-key $key --value 3 $at 'shortLived()' | field transactionHash)
check "amsterdam: trace of a contract made and destroyed" "$(cast rpc --rpc-url $v debug_traceTransaction $tx '{"tracer":"callTracer"}' | python3 -c '
import json,sys
def walk(c): return [c["type"]]+[t for x in c.get("calls",[]) for t in walk(x)]
t=json.load(sys.stdin); print("error" in t, walk(t))')" "False ['CALL', 'CREATE', 'CALL', 'SELFDESTRUCT']"

echo "$checks checks, $failed failed"
[ $failed -eq 0 ]
