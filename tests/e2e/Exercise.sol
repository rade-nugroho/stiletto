// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// Touches every part of the EVM whose price or effect is easy to get wrong.
contract Child {
    uint256 public x;
    constructor(uint256 v) payable { x = v; }
    function bump() external payable { x += 1; }
    function die(address payable to) external { selfdestruct(to); }
    function fail() external pure { revert("child says no"); }
    function burn() external pure { while (true) {} }
}

contract Exercise {
    event Seen(address indexed who, uint256 indexed n, bytes data);
    mapping(uint256 => uint256) public slots;
    uint256 public counter;
    Child public child;

    receive() external payable {}

    function store(uint256 n) external { for (uint256 i; i < n; i++) slots[i] = i + 1; }
    function clear(uint256 n) external { for (uint256 i; i < n; i++) delete slots[i]; }
    function dirty() external { slots[0] = 5; slots[0] = 0; slots[0] = 7; slots[1] = slots[1]; }
    function logs(bytes calldata d) external { emit Seen(msg.sender, d.length, d); emit Seen(address(0), 0, ""); }

    function create(uint256 v) external payable { child = new Child{value: msg.value}(v); child.bump(); }
    function create2(bytes32 salt) external { child = new Child{salt: salt}(1); }
    function collide(bytes32 salt) external {
        new Child{salt: salt}(1);
        try new Child{salt: salt}(1) { revert(); } catch {}
    }
    function shortLived() external payable { Child c = new Child{value: msg.value}(3); c.die(payable(msg.sender)); counter = address(c).code.length; }
    function killChild() external { child.die(payable(address(0xdead))); }

    function swallow() external {
        try child.fail() { revert(); } catch Error(string memory why) { emit Seen(address(child), 1, bytes(why)); }
        (bool ok,) = address(child).call{gas: 30000}(abi.encodeCall(Child.burn, ()));
        require(!ok);
        (ok,) = address(0xbeef).call{value: 1}("");
        counter = ok ? 1 : 2;
    }
    function delegated() external { (bool ok,) = address(child).delegatecall(abi.encodeCall(Child.bump, ())); require(ok); }
    function readOnly() external {
        (bool ok,) = address(child).staticcall{gas: 50000}(abi.encodeCall(Child.bump, ()));
        require(!ok);
        counter += address(child).balance + address(child).codehash.length;
    }

    function transient_(uint256 n) external {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } { tstore(i, add(tload(i), i)) }
            mcopy(0x200, 0x80, 0x100)
            sstore(99, tload(3))
        }
    }

    function math(uint256 a, uint256 b) external {
        unchecked {
            uint256 r = mulmod(a, b, 1e30 + 7) ^ addmod(a, b, b | 1);
            r ^= a ** (b & 0xffff);
            int256 s = int256(a) / (int256(b) | 1);
            s = s % 1000003;
            r ^= uint256(s) ^ uint256(int256(int8(int256(a)))) ^ (a >> (b & 255)) ^ uint256(int256(a) >> (b & 255));
            counter = r;
        }
    }

    function precompiles(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        bytes memory all = abi.encode(ecrecover(h, v, r, s), sha256(abi.encode(h)), ripemd160(abi.encode(h)));
        all = bytes.concat(all, run(5, abi.encode(uint256(32), uint256(32), uint256(32), h, r, s)));
        all = bytes.concat(all, run(6, abi.encode(uint256(1), uint256(2), uint256(1), uint256(2))));
        all = bytes.concat(all, run(7, abi.encode(uint256(1), uint256(2), h)));
        all = bytes.concat(all, run(8, ""));
        bytes memory blake = new bytes(213);
        (blake[3], blake[9], blake[100], blake[212]) = (0x0c, h[1], r[2], 0x01);
        all = bytes.concat(all, run(9, blake));
        all = bytes.concat(all, run(4, all));
        counter = uint256(keccak256(all));
    }
    function run(uint256 n, bytes memory data) internal returns (bytes memory out) {
        bool ok;
        (ok, out) = address(uint160(n)).call{gas: 200000}(data);
        if (!ok) out = "failed";
    }

    function env() external payable {
        counter = uint256(keccak256(abi.encode(block.chainid, msg.sender, tx.origin, msg.value, address(this).balance, gasleft() > 0, block.coinbase.code.length)));
    }
    function deep(uint256 n) external returns (uint256) { return n == 0 ? gasleft() * 0 + 1 : 1 + this.deep(n - 1); }
    function memory_(uint256 n) external { bytes memory b = new bytes(n); counter = uint256(keccak256(b)); }
    function revertAfterWrites() external { slots[7] = 7; counter = 9; revert("undone"); }
    function outOfGas() external { while (true) counter++; }
}
