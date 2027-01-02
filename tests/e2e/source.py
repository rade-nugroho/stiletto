"""Reads small contracts with `stiletto source`. Each fault must be reported at its line, and nothing else anywhere:
beside each fault stand close relatives without it. Needs solc and ./stiletto.

A line with a fault ends in `//! kind`, or several kinds with spaces between."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STILETTO = os.path.abspath(os.path.join(ROOT, "stiletto"))

HEAD = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
interface IERC20 { function transfer(address, uint256) external returns (bool); function transferFrom(address, address, uint256) external returns (bool); function approve(address, uint256) external returns (bool); function balanceOf(address) external view returns (uint256); }
interface Feed { function latestRoundData() external view returns (uint80, int256, uint256, uint256, uint80); function latestAnswer() external view returns (int256); }
interface Hook { function done(uint256) external; }
abstract contract Owned {
    address public owner; event Changed(uint256 to);
    constructor() { owner = msg.sender; }
    modifier onlyOwner() { require(msg.sender == owner, "owner"); _; }
}
abstract contract Guard { uint256 private entered = 1; modifier nonReentrant() { require(entered == 1); entered = 2; _; entered = 1; } }
"""

# A name, and the contracts of one file.
CASES = {
    "reentrancy": """
contract Bank {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function take() external {
        uint256 n = held[msg.sender];
        (bool ok,) = msg.sender.call{value: n}("");
        require(ok);
        held[msg.sender] = 0; //! reentrancy
    }
}
contract BankThroughHelpers {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function _pay(address to, uint256 n) private { (bool ok,) = to.call{value: n}(""); require(ok); }
    function _clear(address who) private {
        held[who] = 0; //! reentrancy
    }
    function take() external { _pay(msg.sender, held[msg.sender]); _clear(msg.sender); }
}
contract BankModifier {
    mapping(address => uint256) public held;
    modifier spends(uint256 n) {
        require(held[msg.sender] >= n);
        _;
        held[msg.sender] -= n; //! reentrancy
    }
    function put() external payable { held[msg.sender] += msg.value; }
    function take(uint256 n) external spends(n) { (bool ok,) = msg.sender.call{value: n}(""); require(ok); }
}
contract BankFirstWrites {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function take() external { uint256 n = held[msg.sender]; held[msg.sender] = 0; (bool ok,) = msg.sender.call{value: n}(""); require(ok); }
}
contract BankLocked is Guard {
    mapping(address => uint256) public held;
    function put() external payable nonReentrant { held[msg.sender] += msg.value; }
    function take() external nonReentrant { uint256 n = held[msg.sender]; (bool ok,) = msg.sender.call{value: n}(""); require(ok); held[msg.sender] = 0; }
}
contract BankBranches {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    // The write and the call are never on one way.
    function take(bool pay) external {
        uint256 n = held[msg.sender];
        if (pay) { held[msg.sender] = 0; (bool ok,) = msg.sender.call{value: n}(""); require(ok); } else { held[msg.sender] = n / 2; }
    }
}
contract BankStipend {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function take() external { payable(msg.sender).transfer(held[msg.sender]); held[msg.sender] = 0; }
}
contract BankOwner is Owned {
    uint256 public paid;
    function pay(address to, uint256 n) external onlyOwner { uint256 p = paid; (bool ok,) = to.call{value: n}(""); require(ok); paid = p + n; emit Changed(n); }
}
""",
    "cross-function reentrancy": """
contract Shared is Guard {
    mapping(address => uint256) public held;
    function put() external payable nonReentrant { held[msg.sender] += msg.value; }
    function take() external nonReentrant {
        uint256 n = held[msg.sender];
        (bool ok,) = msg.sender.call{value: n}("");
        require(ok);
        held[msg.sender] = 0; //! cross-function-reentrancy
    }
    function move(address to, uint256 n) external { held[msg.sender] -= n; held[to] += n; }
}
contract SharedLocked is Guard {
    mapping(address => uint256) public held;
    function put() external payable nonReentrant { held[msg.sender] += msg.value; }
    function take() external nonReentrant { uint256 n = held[msg.sender]; (bool ok,) = msg.sender.call{value: n}(""); require(ok); held[msg.sender] = 0; }
    function move(address to, uint256 n) external nonReentrant { held[msg.sender] -= n; held[to] += n; }
}
contract SharedElse is Guard {
    mapping(address => uint256) public held; mapping(address => uint256) public notes;
    function put() external payable nonReentrant { held[msg.sender] += msg.value; }
    function take() external nonReentrant { uint256 n = held[msg.sender]; (bool ok,) = msg.sender.call{value: n}(""); require(ok); held[msg.sender] = 0; }
    function note(uint256 n) external { notes[msg.sender] = n; }
}
""",
    "read-only reentrancy": """
contract Pool is Guard {
    uint256 public assets; uint256 public shares; mapping(address => uint256) public part;
    function price() external view returns (uint256) { return shares == 0 ? 1e18 : assets * 1e18 / shares; } //! read-only-reentrancy
    function join() external payable nonReentrant { assets += msg.value; shares += msg.value; part[msg.sender] += msg.value; }
    function exit(uint256 n) external nonReentrant {
        part[msg.sender] -= n;
        shares -= n;
        (bool ok,) = msg.sender.call{value: n}("");
        require(ok);
        assets -= n;
    }
}
contract PoolInOrder is Guard {
    uint256 public assets; uint256 public shares; mapping(address => uint256) public part;
    function price() external view returns (uint256) { return shares == 0 ? 1e18 : assets * 1e18 / shares; }
    function join() external payable nonReentrant { assets += msg.value; shares += msg.value; part[msg.sender] += msg.value; }
    function exit(uint256 n) external nonReentrant { part[msg.sender] -= n; shares -= n; assets -= n; (bool ok,) = msg.sender.call{value: n}(""); require(ok); }
}
contract PoolAsksLock {
    uint256 public assets; uint256 public shares; mapping(address => uint256) public part; bool private busy;
    modifier lock() { require(!busy); busy = true; _; busy = false; }
    function price() external view returns (uint256) { require(!busy); return shares == 0 ? 1e18 : assets * 1e18 / shares; }
    function join() external payable lock { assets += msg.value; shares += msg.value; part[msg.sender] += msg.value; }
    function exit(uint256 n) external lock { part[msg.sender] -= n; shares -= n; (bool ok,) = msg.sender.call{value: n}(""); require(ok); assets -= n; }
}
""",
    "missing access check": """
contract Fees is Owned {
    uint256 public fee; mapping(address => bool) public trusted;
    function setFee(uint256 to) external onlyOwner { fee = to; emit Changed(to); }
    function setFeeWithNote(uint256 to, string calldata) external {
        fee = to; //! missing-access-check
        emit Changed(to);
    }
    function trust(address who) external onlyOwner { trusted[who] = true; }
    function trustMany(address[] calldata who) external {
        for (uint256 i; i < who.length; i++) trusted[who[i]] = true; //! missing-access-check
    }
}
contract FeesApart is Owned {
    uint256 public fee; address public to; uint256 public seen; bool private named; address public first;
    function setFee(uint256 x) external onlyOwner { fee = x; emit Changed(x); }
    function setTo(address x) external {
        to = x; //! missing-access-check
    }
    // Nobody picks these.
    function see() external { seen = block.timestamp; }
    function claim(address who) external { require(!named); named = true; first = who; }
}
contract FeesChecked is Owned {
    uint256 public fee; mapping(address => bool) public trusted;
    function _only() internal view { if (msg.sender != owner) revert(); }
    function setFee(uint256 to) external onlyOwner { fee = to; emit Changed(to); }
    function setFeeWithNote(uint256 to, string calldata) external { _only(); fee = to; emit Changed(to); }
    function trust(address who) external onlyOwner { trusted[who] = true; }
    function trustMe() external { trusted[msg.sender] = true; }
}
contract FeesRoles {
    mapping(bytes32 => mapping(address => bool)) private roles; uint256 public fee; event Changed(uint256 to);
    constructor() { roles[0][msg.sender] = true; }
    function has(bytes32 role, address who) public view returns (bool) { return roles[role][who]; }
    modifier only(bytes32 role) { _check(role, msg.sender); _; }
    function _check(bytes32 role, address who) internal view { if (!has(role, who)) revert(); }
    function setFee(uint256 to) external only(0) { fee = to; emit Changed(to); }
    function setFeeToo(uint256 to) external { require(has(0, msg.sender)); fee = to; emit Changed(to); }
    function drop(bytes32 role, address who) external { require(who == msg.sender); roles[role][who] = false; }
    function take(bytes32 role, address who) external only(0) { roles[role][who] = false; }
}
contract Counted is Owned {
    uint256 public total;
    function add(uint256 n) external { total += n; }
    function reset(uint256 to) external onlyOwner { total = to; emit Changed(to); }
}
""",
    "rate without accrual": """
contract Farm is Owned {
    uint256 public rate; uint256 public last; uint256 public index;
    function accrue() public { index += rate * (block.timestamp - last); last = block.timestamp; }
    function setRate(uint256 to) external onlyOwner {
        rate = to; //! rate-without-accrual
        emit Changed(to);
    }
    function setRateTooEarly(uint256 to) external onlyOwner {
        rate = to; //! rate-without-accrual
        accrue();
        emit Changed(to);
    }
}
contract FarmSettled is Owned {
    uint256 public rate; uint256 public last; uint256 public index; uint256 public cap;
    function accrue() public { index += rate * (block.timestamp - last); last = block.timestamp; }
    function setRate(uint256 to) external onlyOwner { accrue(); rate = to; emit Changed(to); }
    // Nothing accrues with the cap.
    function setCap(uint256 to) external onlyOwner { cap = to; emit Changed(to); }
}
contract FarmModifier is Owned {
    uint256 public rate; uint256 public last; uint256 public index; mapping(address => uint256) public stake; uint256 public total;
    modifier settled() { index = current(); last = block.timestamp; _; }
    function current() public view returns (uint256) { return total == 0 ? index : index + rate * (block.timestamp - last) * 1e18 / total; }
    function put(uint256 n) external settled { stake[msg.sender] += n; total += n; }
    function setRate(uint256 to) external onlyOwner settled { rate = to; emit Changed(to); }
}
contract FarmModifierForgotten is Owned {
    uint256 public rate; uint256 public last; uint256 public index; mapping(address => uint256) public stake; uint256 public total;
    modifier settled() { index = current(); last = block.timestamp; _; }
    function current() public view returns (uint256) { return total == 0 ? index : index + rate * (block.timestamp - last) * 1e18 / total; }
    function put(uint256 n) external settled { stake[msg.sender] += n; total += n; }
    function setRate(uint256 to) external onlyOwner {
        rate = to; //! rate-without-accrual
        emit Changed(to);
    }
}
contract FarmPools is Owned {
    struct Pool { uint256 points; uint256 last; uint256 index; } Pool[] public pools;
    function add(uint256 points) external onlyOwner { pools.push(Pool(points, block.timestamp, 0)); }
    function update(uint256 id) public { Pool storage p = pools[id]; p.index += p.points * (block.timestamp - p.last); p.last = block.timestamp; }
    function set(uint256 id, uint256 points) external onlyOwner {
        pools[id].points = points; //! rate-without-accrual
    }
    function setSettled(uint256 id, uint256 points) external onlyOwner { update(id); pools[id].points = points; }
}
""",
    "results thrown away": """
contract Pays {
    IERC20 immutable token; constructor(IERC20 t) { token = t; }
    function a(address to) external { to.call(""); } //! unchecked-call
    function b(address to) external { (, bytes memory r) = to.call(""); emit Got(r); } //! unchecked-call
    function c(address to) external { (bool ok,) = to.call(""); } //! unchecked-call
    function d(address payable to) external { to.send(1); } //! unchecked-call
    function e(address to) external { token.transfer(to, 1); } //! unchecked-transfer
    function f(address from) external { token.transferFrom(from, address(this), 1); } //! unchecked-transfer
    function g(address to) external { token.approve(to, 1); } //! unchecked-transfer
    event Got(bytes r);
}
interface Silent { function transfer(address, uint256) external; }
library Safe { function pay(IERC20 t, address to, uint256 n) internal { (bool ok, bytes memory r) = address(t).call(abi.encodeCall(t.transfer, (to, n))); require(ok && (r.length == 0 || abi.decode(r, (bool)))); } }
contract PaysAndLooks {
    using Safe for IERC20; IERC20 immutable token; Silent immutable quiet; event Done(bool ok);
    constructor(IERC20 t, Silent q) { token = t; quiet = q; }
    function a(address to) external { (bool ok,) = to.call(""); require(ok); }
    function b(address to) external returns (bool ok) { (ok,) = to.call(""); }
    function c(address payable to) external { if (!to.send(1)) revert(); }
    function d(address to) external { require(token.transfer(to, 1)); }
    function e(address to) external { token.pay(to, 1); }
    function f(address to) external { quiet.transfer(to, 1); }
    function g(address to) external { (bool ok,) = to.call(""); emit Done(ok); }
    function h(address to) external returns (bool) { return token.approve(to, 1); }
}
""",
    "numbers": """
contract Divides {
    function a(uint256 x, uint256 y, uint256 z) external pure returns (uint256) { return x / y * z; } //! divide-before-multiply
    function b(uint256 x, uint256 y, uint256 z) external pure returns (uint256) {
        uint256 q = x / y;
        uint256 more = q + 1;
        return more * z; //! divide-before-multiply
    }
}
contract DividesLast {
    function a(uint256 x, uint256 y, uint256 z) external pure returns (uint256) { return x * z / y; }
    // Rounded down to a whole week on purpose.
    function b(uint256 x) external pure returns (uint256) { return x / 1 weeks * 1 weeks; }
    function c(uint256 x, uint256 y, uint256 z) external pure returns (uint256) { return x / y * z + x % y * z / y; }
    function d(uint256 x, uint256 y, uint256 z) external pure returns (uint256) { return x * 1e18 / y * z / 1e18; }
    function e(uint256 x, bool up, uint256 f) external pure returns (uint256) { if (up) { x = x * f; } else { x = x / f; } return x; }
}
contract Cuts {
    mapping(address => uint128) public held;
    function a(uint256 n) external { held[msg.sender] = uint128(n); } //! narrowing-cast
    function _put(uint256 n) internal {
        held[msg.sender] = uint128(n); //! narrowing-cast
    }
    function b(uint256 n) external { _put(n); }
}
contract CutsWithin {
    mapping(address => uint128) public held; uint64 public at; uint256 public low; uint8 public digit;
    function a(uint256 n) external { require(n <= type(uint128).max); held[msg.sender] = uint128(n); }
    function _to128(uint256 n) internal pure returns (uint128) { if (n > type(uint128).max) revert(); return uint128(n); }
    function b(uint256 n) external { held[msg.sender] = _to128(n); }
    function c() external { at = uint64(block.timestamp); }
    function d(uint256 n) external { low = uint128(n); held[msg.sender] = uint128(n >> 128); }
    function e(uint256 n) external { digit = uint8(n % 10); }
    function f(uint64 n) external { held[msg.sender] = uint128(uint256(n)); }
    function _put(uint256 n) internal { held[msg.sender] = uint128(n); }
    function g(uint256 n) external { require(n < 1e20); _put(n); }
    function h(bytes32 w) external pure returns (address) { return address(uint160(uint256(w))); }
}
contract Wraps {
    mapping(address => uint256) public held; uint256 public total;
    function a(uint256 n) external { unchecked { held[msg.sender] -= n; } } //! unchecked-math
    function b(uint256 n) external { unchecked {
        total += n; //! unchecked-math
    } }
}
contract WrapsNot {
    mapping(address => uint256) public held; uint256 public total; uint256 public count;
    function put() external payable { total += msg.value; unchecked { held[msg.sender] += msg.value; } }
    function a(uint256 n) external { require(held[msg.sender] >= n); unchecked { held[msg.sender] -= n; } total -= n; }
    function b(uint256[] calldata xs) external { for (uint256 i; i < xs.length;) { total ^= xs[i]; unchecked { ++i; } } }
    function c() external { unchecked { count += 1; } }
    function d(uint64 x, uint64 y) external pure returns (uint256) { unchecked { return uint256(x) * uint256(y); } }
}
""",
    "rounding": """
library M { function mulDivUp(uint256 a, uint256 b, uint256 c) internal pure returns (uint256) { return (a * b + c - 1) / c; } function mulDivDown(uint256 a, uint256 b, uint256 c) internal pure returns (uint256) { return a * b / c; } }
abstract contract Vault4626 {
    using M for uint256; uint256 public totalAssets = 1; uint256 public totalSupply = 1; address public immutable asset = address(1);
    function grow() external payable { totalAssets += msg.value; totalSupply += 1; }
    function convertToShares(uint256 a) public view returns (uint256) { return a.mulDivDown(totalSupply, totalAssets); }
    function convertToAssets(uint256 s) public view returns (uint256) { return s.mulDivDown(totalAssets, totalSupply); }
    function previewDeposit(uint256 a) public view virtual returns (uint256) { return convertToShares(a); }
    function previewMint(uint256 s) public view virtual returns (uint256) { return s.mulDivUp(totalAssets, totalSupply); }
    function previewRedeem(uint256 s) public view virtual returns (uint256) { return convertToAssets(s); }
    function previewWithdraw(uint256 a) public view virtual returns (uint256) { return a.mulDivUp(totalSupply, totalAssets); }
}
contract VaultRight is Vault4626 {}
contract VaultAlsoRight is Vault4626 { function previewDeposit(uint256 a) public view override returns (uint256) { return a * totalSupply / totalAssets; } }
contract VaultWrong is Vault4626 {
    using M for uint256;
    function previewWithdraw(uint256 a) public view override returns (uint256) { return a.mulDivDown(totalSupply, totalAssets); } //! rounding-differs
    function previewDeposit(uint256 a) public view override returns (uint256) { return a.mulDivUp(totalSupply, totalAssets); } //! rounding-differs
}
contract Shop {
    using M for uint256; uint256 public price = 3; uint256 public sold; function setPrice() external payable { price = msg.value; }
    function quoteBuy(uint256 n) external view returns (uint256) { return n.mulDivUp(price, 10); }
    function buy(uint256 n) external payable { require(msg.value == n.mulDivDown(price, 10)); sold += n; } //! rounding-differs
    function quoteSell(uint256 n) external view returns (uint256) { return n.mulDivDown(price, 10); }
    function sell(uint256 n) external view returns (uint256) { return n * price / 10; }
}
""",
    "signatures": """
abstract contract Domain {
    bytes32 immutable DOMAIN; constructor() { DOMAIN = keccak256(abi.encode(block.chainid, address(this))); }
    function digest(bytes32 h) internal view returns (bytes32) { return keccak256(abi.encodePacked("\\x19\\x01", DOMAIN, h)); }
}
contract Permits is Domain {
    mapping(address => uint256) public nonces; mapping(address => uint256) public allowed;
    function permit(address who, uint256 n, uint8 v, bytes32 r, bytes32 s) external {
        address by = ecrecover(digest(keccak256(abi.encode(who, n, nonces[who]++))), v, r, s); //! zero-signer
        require(by == who);
        allowed[who] = n;
    }
    function permitAgain(address who, uint256 n, uint8 v, bytes32 r, bytes32 s) external {
        address by = ecrecover(digest(keccak256(abi.encode(who, n))), v, r, s); //! signature-replay
        require(by == who && by != address(0));
        allowed[who] = n;
    }
    function permitAnywhere(address who, uint256 n, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 h = keccak256(abi.encode(who, n, nonces[who]++));
        address by = ecrecover(h, v, r, s); //! signature-replay
        require(by != address(0) && by == who);
        allowed[who] = n;
    }
}
contract PermitsRight is Domain {
    mapping(address => uint256) public nonces; mapping(address => uint256) public allowed; mapping(bytes32 => bool) public used;
    function _by(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address a) { a = ecrecover(h, v, r, s); if (a == address(0)) revert(); }
    function permit(address who, uint256 n, uint8 v, bytes32 r, bytes32 s) external { require(_by(digest(keccak256(abi.encode(who, n, nonces[who]++))), v, r, s) == who); allowed[who] = n; }
    function permitOnce(address who, uint256 n, bytes32 salt, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 h = keccak256(abi.encode(block.chainid, address(this), who, n, salt));
        require(!used[h]); used[h] = true;
        require(_by(h, v, r, s) == who); allowed[who] = n;
    }
    function check(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) { return _by(keccak256(abi.encode(h)), v, r, s); }
}
contract Packs {
    function a(string calldata x, string calldata y) external pure returns (bytes32) { return keccak256(abi.encodePacked(x, y)); } //! packed-hash
    function b(bytes calldata x, uint256[] calldata y) external pure returns (bytes32) {
        bytes memory all = abi.encodePacked(x, y);
        return keccak256(all); //! packed-hash
    }
}
contract PacksApart {
    string constant NAME = "packs";
    function a(string calldata x, string calldata y) external pure returns (bytes32) { return keccak256(abi.encode(x, y)); }
    function b(string calldata x, uint256 y) external pure returns (bytes32) { return keccak256(abi.encodePacked(x, y)); }
    function c(string calldata x) external pure returns (bytes32) { return keccak256(abi.encodePacked("name", NAME, x)); }
    function e(bytes calldata x) external pure returns (bytes32) { return keccak256(abi.encodePacked("\\x19Ethereum Signed Message:\\n", bytes(digits(x.length)), x)); }
    function digits(uint256 n) internal pure returns (string memory) { return n == 32 ? "32" : "0"; }
    function d(string calldata x, string calldata y) external pure returns (string memory) { return string(abi.encodePacked(x, y)); }
}
""",
    "price feeds": """
contract Prices {
    Feed immutable feed; constructor(Feed f) { feed = f; }
    function a() external view returns (uint256) { (, int256 p,,,) = feed.latestRoundData(); return uint256(p); } //! stale-oracle
    function b() external view returns (uint256) {
        (, int256 p,, uint256 at,) = feed.latestRoundData(); //! stale-oracle
        require(block.timestamp - at < 1 hours);
        return uint256(p);
    }
    function c() external view returns (uint256) {
        (, int256 p,,,) = feed.latestRoundData(); //! stale-oracle
        require(p > 0);
        return uint256(p);
    }
    function d() external view returns (int256) { return feed.latestAnswer(); } //! stale-oracle
}
contract PricesFresh {
    Feed immutable feed; constructor(Feed f) { feed = f; }
    function a() external view returns (uint256) { (, int256 p,, uint256 at,) = feed.latestRoundData(); require(p > 0 && block.timestamp - at < 1 hours); return uint256(p); }
    function b() external view returns (uint256) { (, int256 p,, uint256 at,) = feed.latestRoundData(); uint256 x = uint256(p); uint256 age = block.timestamp - at; if (x == 0 || age > 1 days) revert(); return x; }
    function c() external view returns (uint80, int256, uint256, uint256, uint80) { return feed.latestRoundData(); }
    function d() external view returns (uint256) { (, int256 p,, uint256 at,) = feed.latestRoundData(); _check(p, at); return uint256(p); }
    function _check(int256 p, uint256 at) internal view { require(p > 0 && at + 1 hours > block.timestamp); }
}
""",
    "chance and origin": """
contract Lottery {
    address[] public players; address public winner;
    function join() external { players.push(msg.sender); }
    function a() external { winner = players[uint256(keccak256(abi.encodePacked(block.timestamp, msg.sender))) % players.length]; } //! weak-randomness
    function b() external { winner = players[block.timestamp % players.length]; } //! weak-randomness
    function c() external { if (uint256(blockhash(block.number - 1)) % 2 == 0) winner = msg.sender; } //! weak-randomness
    function d() external { if (block.prevrandao % 6 == 0) winner = msg.sender; } //! weak-randomness
}
contract Epochs {
    mapping(uint256 => uint256) public at; uint256 constant WEEK = 7 days; uint256 public span = 1 hours; bytes32 public id;
    function a() external { at[block.timestamp - block.timestamp % WEEK] = 1; }
    function b() external payable { at[block.timestamp % span] = 1; span = msg.value; }
    function c() external { id = keccak256(abi.encode(block.timestamp, msg.sender)); }
    function d(uint256 seed) external { at[uint256(keccak256(abi.encode(seed))) % 10] = 1; }
}
contract Origins is Owned {
    uint256 public x; mapping(address => bool) public ok; function allow() external { ok[msg.sender] = true; }
    function a() external { require(tx.origin == owner); x += 1; } //! tx-origin
    function b() external { if (!ok[tx.origin]) revert(); x += 1; } //! tx-origin
}
contract OriginsHarmless is Owned {
    event By(address who); uint256 public x;
    function a() external { emit By(tx.origin); x += 1; }
    // Only keeps contracts out.
    function b() external { require(msg.sender == tx.origin); x += 1; }
    function c() external { require(msg.sender == owner); x += 1; }
}
""",
    "loops": """
contract Shares {
    address payable[] public holders; uint256 public each;
    function join() external { holders.push(payable(msg.sender)); }
    function pay() external payable {
        for (uint256 i; i < holders.length; i++) { (bool ok,) = holders[i].call{value: 1}(""); require(ok); } //! unbounded-loop
        each += 1;
    }
    function payCached() external payable {
        uint256 n = holders.length;
        for (uint256 i; i < n; i++) { _pay(holders[i]); } //! unbounded-loop
        each += 1;
    }
    function _pay(address to) internal { (bool ok,) = to.call{value: 1}(""); require(ok); }
}
contract SharesInParts {
    address[] public holders; uint256 public count;
    function join() external { holders.push(msg.sender); }
    function pay(uint256 from, uint256 to) external payable { for (uint256 i = from; i < to; i++) { (bool ok,) = holders[i].call{value: 1}(""); require(ok); } count += 1; }
    function tally() external { for (uint256 i; i < holders.length; i++) count += i; }
    function paySome(address[] calldata list) external payable { for (uint256 i; i < list.length; i++) { (bool ok,) = list[i].call{value: 1}(""); require(ok); } count += 1; }
}
contract FixedList {
    address[3] public three = [address(1), address(2), address(3)]; uint256 public count;
    function pay() external payable { for (uint256 i; i < three.length; i++) { (bool ok,) = three[i].call{value: 1}(""); require(ok); } count += 1; }
}
contract Mints {
    mapping(address => uint256) public held;
    function many(uint256 n) external payable { for (uint256 i; i < n; i++) { require(msg.value >= 1 ether); held[msg.sender] += 1; } } //! value-in-loop
    function _one() internal { require(msg.value >= 1 ether); held[msg.sender] += 1; }
    function manyToo(uint256 n) external payable {
        for (uint256 i; i < n; i++) _one(); //! value-in-loop
    }
}
contract MintsOnce {
    mapping(address => uint256) public held;
    function many(uint256 n) external payable { require(msg.value == n * 1 ether); for (uint256 i; i < n; i++) held[msg.sender] += 1; }
    function manyAfter(uint256[] calldata xs) external payable { uint256 sum; for (uint256 i; i < xs.length; i++) { sum += xs[i]; } require(msg.value == sum); held[msg.sender] += sum; }
    function first(uint256[] calldata xs) external payable { for (uint256 i; i < xs.length; i++) { if (xs[i] > 5) { held[msg.sender] += msg.value; return; } } }
    function manyLeft(uint256 n) external payable { uint256 left = msg.value; for (uint256 i; i < n; i++) { left -= 1 ether; held[msg.sender] += 1; } }
}
contract Batch {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function multicall(bytes[] calldata data) external payable { for (uint256 i; i < data.length; i++) { (bool ok,) = address(this).delegatecall(data[i]); require(ok); } } //! value-in-multicall
}
contract BatchUnpaid {
    mapping(address => uint256) public held;
    function put() external payable { held[msg.sender] += msg.value; }
    function multicall(bytes[] calldata data) external { for (uint256 i; i < data.length; i++) { (bool ok,) = address(this).delegatecall(data[i]); require(ok); } }
}
contract BatchNoValue {
    mapping(address => uint256) public held;
    function put(uint256 n) external payable { held[msg.sender] += n; }
    function multicall(bytes[] calldata data) external payable { for (uint256 i; i < data.length; i++) { (bool ok,) = address(this).delegatecall(data[i]); require(ok); } }
}
""",
    "setting up": """
abstract contract Initializable {
    uint8 private version; bool private running;
    modifier initializer() { require(!running && version < 1); version = 1; running = true; _; running = false; }
    function _disableInitializers() internal { version = 255; }
}
contract Opens { //! implementation-open
    address public owner; bool private done;
    function initialize(address to) external { require(!done); done = true; owner = to; }
}
contract OpensToo is Initializable { //! implementation-open
    address public owner; function initialize(address to) external initializer { owner = to; }
}
contract Shut is Initializable { address public owner; constructor() { _disableInitializers(); } function initialize(address to) external initializer { owner = to; } }
contract ShutByHand { address public owner; bool private done; constructor() { done = true; } function initialize(address to) external { require(!done); done = true; owner = to; } }
contract ShutByModifier is Initializable { address public owner; constructor() initializer {} function initialize(address to) external initializer { owner = to; } }
contract Anyone {
    address public owner;
    function initialize(address to) external { owner = to; } //! open-initialiser
}
contract OnlyMaker { address public owner; address immutable maker = msg.sender; function initialize(address to) external { require(msg.sender == maker); owner = to; } }
contract PerPool { mapping(bytes32 => uint256) public price; function initialize(bytes32 pool, uint256 p) external { require(price[pool] == 0); price[pool] = p; } function initiate(uint256 p) external { price[keccak256(abi.encode(msg.sender))] = p; } }
""",
    "storage": """
contract Base { uint256 private total; function add() public virtual { total += 1; } }
contract Hides is Base {
    uint256 private total; //! shadowed-variable
    function add() public override { super.add(); total += 2; }
}
contract HidesNot is Base { uint256 private total2; function add() public override { super.add(); total2 += 2; } }
contract HidesInside is Base { uint256 private sum; function add() public override { uint256 total = 3; super.add(); sum += total; } }
abstract contract Plain { uint256 public p; function _p() internal { p += 1; } }
contract NotUpgraded is Plain { uint256 public q; function f() external { _p(); q += 1; } }
contract Unused is Owned {
    uint256 public never; //! never-written
    uint256 private written; //! never-read
    uint256 private nothing; //! unused-variable
    uint256[4] private __gap; uint256 public seen; bytes32 private asm_;
    function a() external { written = 1; seen += 1; assembly { sstore(asm_.slot, add(sload(asm_.slot), 1)) } }
    function b() external view returns (uint256) { return never; }
}
contract UsedByPointer {
    struct Item { uint256 n; } mapping(address => Item) private items; uint256 private start = 5; uint256 public at;
    function _bump(Item storage i) internal { i.n += 1; }
    function a() external { _bump(items[msg.sender]); at = start; }
}
contract Settings is Owned {
    uint256 public fee; address public to;
    function setFee(uint256 x) external onlyOwner { fee = x; } //! silent-change
    function setTo(address x) external onlyOwner { _set(x); } //! silent-change
    function _set(address x) internal { to = x; }
}
contract SettingsTold is Owned {
    uint256 public fee; uint256 public count;
    function setFee(uint256 x) external onlyOwner { fee = x; _tell(x); }
    function _tell(uint256 x) internal { emit Changed(x); }
    function tick() external onlyOwner { count += 1; }
    function free(uint256 x) external { count += x; }
}
abstract contract Initializable { uint8 private version; modifier initializer() { require(version < 1); version = 1; _; } }
abstract contract Part is Initializable { //! missing-gap
    uint256 public a; function _a() internal { a += 1; }
}
abstract contract PartWithGap is Initializable { uint256 public b; uint256[49] private __gap; function _b() internal { b += 1; } }
contract Whole is Part, PartWithGap { uint256 public c; constructor() initializer {} function initialize() external initializer { _a(); _b(); c += 1; } }
""",
}

# Versions of one contract, and what becomes of each variable.
OLD = """contract V {
    struct S { uint128 a; uint128 b; } address public owner; bool public on; uint256 public total; mapping(address => S) public part; uint256[10] private __gap; uint256 public last;
    function f() external { owner = msg.sender; on = true; total += 1; part[msg.sender].a = 1; last = __gap[0]; }
}"""
NEXT = {
    "the same": (OLD, {}),
    "one put in the gap": (OLD.replace("uint256[10] private __gap;", "uint256 public more; uint256[9] private __gap;"), {}),
    "one put at the end": (OLD.replace("uint256 public last;", "uint256 public last; uint256 public more;"), {}),
    "one put first": (OLD.replace("address public owner;", "uint256 public more; address public owner;"),
                      {"V.owner": "layout-moved", "V.on": "layout-moved", "V.total": "layout-moved", "V.part": "layout-moved", "V.last": "layout-moved"}),
    "another type": (OLD.replace("uint256 public total;", "int256 public total;"), {"V.total": "layout-retyped"}),
    "a struct's order": (OLD.replace("uint128 a; uint128 b;", "uint64 x; uint128 a; uint128 b;"), {"V.part": "layout-retyped"}),
    "a struct's end": (OLD.replace("uint128 a; uint128 b;", "uint128 a; uint128 b; uint256 c;"), {"V.part": "layout-changed"}),
    "the gap forgotten": (OLD.replace("uint256[10] private __gap;", "uint256 public more; uint256[10] private __gap;"), {"V.last": "layout-moved"}),
    "another name": (OLD.replace("total", "sum"), {"V.total": "layout-changed"}),
}


def compile_tree(text, folder, name):
    path = os.path.join(folder, name + ".sol")
    with open(path, "w") as f:
        f.write(text)
    done = subprocess.run(["solc", "--combined-json", "ast", name + ".sol"], cwd=folder, capture_output=True, text=True)
    if done.returncode:
        sys.exit("%s does not compile:\n%s" % (name, done.stderr))
    out = os.path.join(folder, name + ".json")
    with open(out, "w") as f:
        f.write(done.stdout)
    return out


def source(*args):
    """What the command prints as JSON, or its complaint."""
    done = subprocess.run([STILETTO, "source", *args, "--json"], capture_output=True, text=True, timeout=60)
    if done.returncode not in (0, 2):
        return None, "ended with %d: %s" % (done.returncode, done.stderr)
    return (json.loads(done.stdout), "") if done.returncode == 0 else (None, done.stderr)


failed = []
checks = 0


def check(name, got, want):
    global checks
    checks += 1
    if got != want:
        failed.append(name)
        print("FAIL %s\n  got  %s\n  want %s" % (name, got, want))


def faults(folder):
    for name, text in CASES.items():
        text = HEAD + text
        want = set()
        for i, line in enumerate(text.split("\n"), 1):
            if "//!" in line:
                want |= {(i, k) for k in line.split("//!")[1].split()}
        got, why = source(compile_tree(text, folder, re.sub(r"\W", "_", name)))
        if got is None:
            check(name, why, "a result")
            continue
        found = {(int(f["at"].rsplit(":", 1)[1]), f["kind"]) for f in got["findings"]}
        for line, kind in sorted(want):
            check("%s: %s at line %d" % (name, kind, line), (line, kind) in found, True)
        lines = text.split("\n")
        check("%s: nothing else" % name, sorted((l, k, lines[l - 1].strip()[:90]) for l, k in found - want), [])
        check("%s: all followed" % name, got.get("partial"), None)


def layouts(folder):
    old = compile_tree(HEAD + OLD, folder, "old")
    got, _ = source(old, "--contract", "V")
    check("layout", [(s["name"], s["slot"], s["offset"], s["bytes"]) for s in got["contracts"][0]["layout"]],
          [("owner", 0, 0, 20), ("on", 0, 20, 1), ("total", 1, 0, 32), ("part", 2, 0, 32), ("__gap", 3, 0, 320), ("last", 13, 0, 32)])
    for name, (text, want) in NEXT.items():
        got, why = source(old, "--next", compile_tree(HEAD + text, folder, "next"))
        check("next version, " + name, why or {f["in"]: f["kind"] for f in got["findings"] if f["kind"].startswith("layout-")}, want)


def solc_agrees(folder):
    """Places of variables, against solc's own account of them."""
    text = HEAD + """
type Small is uint64; enum E { A, B } struct In { uint8 a; uint256 b; uint8 c; } struct Out { In x; uint16 y; In[2] z; }
contract Root { uint8 a; uint128 b; uint256 constant C = 1; uint256 immutable D = 2; }
contract Mid is Root { address c; bool d; Small e; E f; bytes3 g; string h; bytes i; Out j; uint8 k; }
contract Top is Mid { uint8[33] l; uint64[3] m; uint256[2][3] n; mapping(uint256 => Out) o; function() external p; function() internal q; IERC20 r; int24 s; uint8 t; Out[] u; bytes16[5] v; uint8 w; }
"""
    tree = compile_tree(text, folder, "order")
    done = subprocess.run(["solc", "--combined-json", "storage-layout", "order.sol"], cwd=folder, capture_output=True, text=True)
    want = json.loads(done.stdout)["contracts"]["order.sol:Top"]["storage-layout"]["storage"]
    got, _ = source(tree, "--contract", "Top")
    check("solc's layout", [(s["name"], str(s["slot"]), s["offset"]) for s in got["contracts"][0]["layout"]], [(s["label"], s["slot"], s["offset"]) for s in want])


def inputs(folder):
    """The files that tools leave behind, and files that are nothing of the kind."""
    text = HEAD + CASES["reentrancy"]
    tree = compile_tree(text, folder, "kinds")
    plain = json.load(open(tree))
    ast = plain["sources"]["kinds.sol"]["AST"]
    want = sorted(f["at"] for f in source(tree)[0]["findings"])
    check("there is something to find", len(want) >= 3, True)

    def put(name, what):
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(what if isinstance(what, str) else json.dumps(what))
        return path

    def places(path):
        got, why = source(path)
        return why or sorted(f["at"] for f in got["findings"])

    put("p/src/kinds.sol", text)
    ours = json.loads(json.dumps(ast).replace('"absolutePath": "kinds.sol"', '"absolutePath": "src/kinds.sol"'))
    moved = [w.replace("kinds.sol", "src/kinds.sol") for w in want]
    for c in ("Bank", "BankLocked"):
        put("p/out/kinds.sol/%s.json" % c, {"abi": [], "ast": ours})
    check("an artifact", places(os.path.join(folder, "p/out/kinds.sol/Bank.json")), moved)
    check("an out folder", places(os.path.join(folder, "p/out")), moved)
    check("standard JSON", places(put("p/standard.json", {"sources": {"src/kinds.sol": {"id": 0, "ast": ours}}})), moved)
    build = put("q/out/build-info/1.json", {"input": {"sources": {"src/kinds.sol": {"content": text}}}, "output": {"sources": {"src/kinds.sol": {"id": 0, "ast": ours}}}})
    check("a build-info file, without the sources beside it", places(build), moved)
    check("a folder with nothing but build-info", places(os.path.join(folder, "q/out")), moved)
    # Without the source, or with one that has changed since, lines would be wrong.
    check("no source", all("@" in p for p in places(put("r/standard.json", {"sources": {"a": {"ast": ours}}}))), True)
    put("s/src/kinds.sol", "// changed\n" + text)
    check("another source", all("@" in p for p in places(put("s/standard.json", {"sources": {"a": {"ast": ours}}}))), True)
    for name, what in {"no tree": {"abi": [], "bytecode": {"object": "0x"}}, "not JSON": "contract X {}", "empty": "", "a list": [1, 2], "a number": "5", "no tree in sources": {"sources": {"a": {"id": 1}}},
                       "the old form": {"sources": {"a": {"AST": {"name": "SourceUnit", "children": []}}}}, "cut off": json.dumps(plain)[:-5000]}.items():
        got, why = source(put("bad.json", what))
        check("refused: " + name, got is None and why.startswith("stiletto: "), True)
    got, why = source(os.path.join(folder, "nowhere"))
    check("refused: no such file", got is None and "stiletto: " in why, True)
    got, why = source("/dev/zero")
    check("refused: a device", got is None and "stiletto: " in why, True)


def hostile(folder):
    """Trees no compiler makes: they may say anything, but must end, and not in a crash."""
    import copy
    import random
    plain = json.load(open(compile_tree(HEAD + CASES["signatures"] + CASES["rate without accrual"] + CASES["storage"].replace("contract Base ", "contract Base2 ").replace("is Base ", "is Base2 "), folder, "odd")))
    pick = random.Random(7)

    def nodes(x, out):
        if isinstance(x, dict):
            out.append(x)
            for y in x.values():
                nodes(y, out)
        elif isinstance(x, list):
            for y in x:
                nodes(y, out)
        return out

    def run(name, tree):
        path = os.path.join(folder, "hostile.json")
        with open(path, "w") as f:
            f.write(tree if isinstance(tree, str) else json.dumps(tree))
        try:
            got, why = source(path)
            check("hostile: " + name, "" if got is not None or why.startswith("stiletto: ") else why, "")
        except subprocess.TimeoutExpired:
            check("hostile: " + name, "no end", "an end")

    for turn in range(40):
        tree = copy.deepcopy(plain)
        all_nodes = nodes(tree["sources"], [])
        ids = [n["id"] for n in all_nodes if isinstance(n.get("id"), int)]
        for n in pick.sample(all_nodes, 60):
            key = pick.choice(list(n) or ["id"])
            n[key] = pick.choice([None, -1, 2**63, "", "\u00e9", "uint\u00e9[\u00e9", "preview\u00e9", "x" * 50, [], {}, [None, None], True, pick.choice(ids), copy.deepcopy(pick.choice(all_nodes)) if turn % 2 else 0])
        for n in pick.sample(all_nodes, 60):
            if "referencedDeclaration" in n:
                n["referencedDeclaration"] = pick.choice(ids)
        run("changed at random, %d" % turn, tree)

    def unit(*parts):
        return {"sources": {"a": {"ast": {"nodeType": "SourceUnit", "id": 1, "absolutePath": "a.sol", "src": "0:1:0", "nodes": list(parts)}}}}

    def contract(i, bases, *parts):
        return {"nodeType": "ContractDefinition", "id": i, "name": "C%d" % i, "contractKind": "contract", "src": "0:1:0", "linearizedBaseContracts": bases, "nodes": list(parts)}

    def function(i, name, body, mods=(), params=()):
        return {"nodeType": "FunctionDefinition", "id": i, "name": name, "kind": "function", "visibility": "public", "src": "0:1:0", "modifiers": list(mods),
                "parameters": {"nodeType": "ParameterList", "parameters": list(params)}, "body": {"nodeType": "Block", "statements": body}}

    def call(i):
        return {"nodeType": "ExpressionStatement", "expression": {"nodeType": "FunctionCall", "kind": "functionCall", "arguments": [],
                "expression": {"nodeType": "Identifier", "name": "f", "referencedDeclaration": i, "typeDescriptions": {"typeIdentifier": "t_function_internal_nonpayable$"}}}}

    run("bases in a circle", unit(contract(2, [2, 3]), contract(3, [3, 2])))
    run("functions in a circle", unit(contract(2, [2], function(3, "a", [call(4)]), function(4, "b", [call(3), call(4)]))))
    run("a long chain of calls", unit(contract(2, [2], *[function(10 + i, "f%d" % i, [call(11 + i)]) for i in range(5000)])))
    run("calls that double", unit(contract(2, [2], *[function(10 + i, "f%d" % i, [call(11 + i)] * 2) for i in range(60)])))
    twice = {"nodeType": "ModifierDefinition", "id": 5, "name": "m", "src": "0:1:0", "body": {"nodeType": "Block", "statements": [{"nodeType": "PlaceholderStatement"}] * 2}}
    use = {"nodeType": "ModifierInvocation", "modifierName": {"nodeType": "IdentifierPath", "name": "m", "referencedDeclaration": 5}}
    run("modifiers that double", unit(contract(2, [2], twice, function(3, "a", [], [use] * 60))))
    struct = [{"nodeType": "StructDefinition", "id": 100 + i, "name": "S%d" % i, "members": [{"nodeType": "VariableDeclaration", "name": "m", "typeName": {"nodeType": "UserDefinedTypeName", "referencedDeclaration": 101 + i % 30}}] * 2} for i in range(40)]
    var = {"nodeType": "VariableDeclaration", "id": 50, "name": "v", "stateVariable": True, "src": "0:1:0", "typeName": {"nodeType": "UserDefinedTypeName", "referencedDeclaration": 100}}
    run("structs in structs", unit(contract(2, [2], *struct, var)))
    deep = {"nodeType": "Literal"}
    for _ in range(300):
        deep = {"nodeType": "BinaryOperation", "operator": "&&", "leftExpression": deep, "rightExpression": {"nodeType": "Literal"}}
    run("a deep expression", unit(contract(2, [2], function(3, "a", [{"nodeType": "ExpressionStatement", "expression": deep}]))))
    run("nested without end", "[" * 2_000_000)
    run("the same number everywhere", unit(*[contract(2, [2] * 50, function(2, "f", [call(2)] * 5)) for _ in range(300)]))


def main():
    with tempfile.TemporaryDirectory() as folder:
        faults(folder)
        layouts(folder)
        solc_agrees(folder)
        inputs(folder)
        hostile(folder)
    print("%d checks, %d failed" % (checks, len(failed)))
    sys.exit(1 if failed else 0)


if not shutil.which("solc"):
    sys.exit("needs solc")
main()
