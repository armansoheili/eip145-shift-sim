"""EIP-145 bitwise shifting simulator (pure Python, no dependencies).

Before Constantinople the EVM had no shift instructions: ``x << n`` was
spelled ``x * 2**n`` and ``x >> n`` was ``x / 2**n``, paying for an EXP
every time.  EIP-145 added three opcodes, all costing G_verylow = 3 gas:

    SHL  0x1b   logical shift left
    SHR  0x1c   logical shift right
    SAR  0x1d   arithmetic (sign-extending) shift right

Stack order: the shift amount is on top, the value below it, so
``PUSH1 value PUSH1 shift SHL`` computes ``value << shift``.

Semantics on 256-bit words (shift amounts are full 256-bit words too):

* shift >= 256: SHL and SHR produce 0.  SAR produces 0 for a
  non-negative value and 2**256 - 1 (all ones, i.e. -1) for a negative
  one -- the sign bit fills the whole word.
* SHL drops bits that fall off the top (arithmetic is mod 2**256).
* SAR treats the value as a two's-complement signed integer and rounds
  toward negative infinity, exactly like Python's ``>>`` on negatives.

Run the doctests with:  python3 -m doctest eip145.py -v
Or a small demo with:   python3 eip145.py
"""

WORD_BITS = 256
MOD = 1 << WORD_BITS
MASK = MOD - 1
SIGN_BIT = 1 << (WORD_BITS - 1)

SHL_OPCODE = 0x1B
SHR_OPCODE = 0x1C
SAR_OPCODE = 0x1D
SHIFT_GAS = 3  # G_verylow, same tier as ADD / LT / EQ

# Pre-Constantinople workaround costs, for comparison.
EXP_BASE_GAS = 10
EXP_BYTE_GAS = 50  # per byte of the exponent (post EIP-160)
MUL_GAS = 5
DIV_GAS = 5
SDIV_GAS = 5

OPCODES = {"SHL": SHL_OPCODE, "SHR": SHR_OPCODE, "SAR": SAR_OPCODE}


def _word(value):
    """Coerce an int to an unsigned 256-bit EVM word."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("EVM words are ints")
    return value & MASK


def is_negative(value):
    """True when the sign bit (bit 255) of the word is set.

    >>> is_negative(0), is_negative(1), is_negative(2**255 - 1)
    (False, False, False)
    >>> is_negative(2**255), is_negative(2**256 - 1)
    (True, True)
    """
    return bool(_word(value) & SIGN_BIT)


def to_signed(value):
    """Interpret a 256-bit word as a two's-complement signed integer.

    >>> to_signed(0), to_signed(42)
    (0, 42)
    >>> to_signed(2**256 - 1), to_signed(2**255)
    (-1, -57896044618658097711785492504343953926634992332820282019728792003956564819968)
    """
    value = _word(value)
    return value - MOD if value & SIGN_BIT else value


def from_signed(number):
    """Encode a signed integer (in int256 range) as a 256-bit word.

    >>> from_signed(0), from_signed(-1), from_signed(-2)
    (0, 115792089237316195423570985008687907853269984665640564039457584007913129639935, 115792089237316195423570985008687907853269984665640564039457584007913129639934)
    >>> from_signed(to_signed(12345))
    12345
    """
    if not -(1 << 255) <= number < (1 << 255):
        raise ValueError("outside int256 range")
    return number & MASK


def shl(shift, value):
    """SHL: ``value << shift`` modulo 2**256; shift >= 256 gives 0.

    >>> shl(0, 1), shl(1, 1), shl(8, 0xFF)
    (1, 2, 65280)
    >>> shl(255, 1) == 2**255
    True
    >>> shl(256, 1), shl(1000, 12345)
    (0, 0)
    >>> hex(shl(4, 0xF000))  # bits falling off the top are dropped
    '0xf0000'
    >>> shl(1, 2**255)  # the sign bit shifts out, leaving zero
    0
    """
    shift, value = _word(shift), _word(value)
    if shift >= WORD_BITS:
        return 0
    return (value << shift) & MASK


def shr(shift, value):
    """SHR: logical ``value >> shift``; zeros enter from the top.

    >>> shr(0, 0xFF), shr(4, 0xFF), shr(8, 0xFF)
    (255, 15, 0)
    >>> shr(255, 2**255), shr(256, 2**255)
    (1, 0)
    >>> shr(1, 2**256 - 1) == 2**255 - 1  # no sign extension
    True
    """
    shift, value = _word(shift), _word(value)
    if shift >= WORD_BITS:
        return 0
    return value >> shift


def sar(shift, value):
    """SAR: arithmetic shift right; the sign bit is replicated.

    >>> sar(1, 16), sar(2, 16)
    (8, 4)
    >>> to_signed(sar(1, from_signed(-16)))
    -8
    >>> to_signed(sar(1, from_signed(-15)))  # rounds toward -infinity
    -8
    >>> sar(256, 12345), sar(1000, from_signed(-1)) == MASK
    (0, True)
    >>> sar(255, from_signed(-12345)) == MASK  # collapses to -1
    True
    >>> sar(255, 12345)
    0
    """
    shift, value = _word(shift), _word(value)
    if shift >= WORD_BITS:
        return MASK if value & SIGN_BIT else 0
    return (to_signed(value) >> shift) & MASK


def shift(name, shift_amount, value):
    """Dispatch by opcode name ("SHL" / "SHR" / "SAR", case-insensitive).

    >>> shift("SHL", 3, 1), shift("shr", 3, 64), shift("SAR", 3, 64)
    (8, 8, 8)
    >>> shift("ROL", 1, 1)
    Traceback (most recent call last):
    ...
    ValueError: unknown shift opcode: 'ROL'
    """
    ops = {"SHL": shl, "SHR": shr, "SAR": sar}
    try:
        return ops[name.upper()](shift_amount, value)
    except (KeyError, AttributeError):
        raise ValueError(f"unknown shift opcode: {name!r}") from None


def exp_gas(exponent):
    """Gas of EXP with the given exponent: 10 + 50 per exponent byte.

    >>> exp_gas(0), exp_gas(1), exp_gas(255), exp_gas(256)
    (60, 60, 60, 110)
    """
    exponent = _word(exponent)
    byte_len = max(1, (exponent.bit_length() + 7) // 8)
    return EXP_BASE_GAS + EXP_BYTE_GAS * byte_len


def legacy_shift_gas(name, shift_amount):
    """Pre-EIP-145 cost of shifting via EXP + MUL/DIV/SDIV.

    ``value << n`` was ``value * 2**n``: an EXP (exponent n) plus a MUL.
    Even the cheapest shift therefore cost 65 gas instead of 3.

    >>> legacy_shift_gas("SHL", 1), legacy_shift_gas("SHR", 1)
    (65, 65)
    >>> legacy_shift_gas("SAR", 300)  # 2-byte exponent
    115
    """
    mul_div = {"SHL": MUL_GAS, "SHR": DIV_GAS, "SAR": SDIV_GAS}
    try:
        return exp_gas(shift_amount) + mul_div[name.upper()]
    except (KeyError, AttributeError):
        raise ValueError(f"unknown shift opcode: {name!r}") from None


def gas_saved(name, shift_amount):
    """Gas EIP-145 saves versus the EXP workaround for one shift.

    >>> gas_saved("SHL", 1), gas_saved("SHR", 8)
    (62, 62)
    >>> gas_saved("SHL", 1) / SHIFT_GAS > 20  # >20x cheaper
    True
    """
    return legacy_shift_gas(name, shift_amount) - SHIFT_GAS


def pack_fields(fields):
    """Pack (value, bit_width) fields into one word, first field on top.

    A typical use of SHL: building a packed storage slot.  Raises if the
    fields overflow 256 bits or a value does not fit its width.

    >>> hex(pack_fields([(0xAB, 8), (0xCD, 8)]))
    '0xabcd'
    >>> pack_fields([(1, 1), (0, 255)]) == 2**255
    True
    >>> pack_fields([(256, 8)])
    Traceback (most recent call last):
    ...
    ValueError: value 256 does not fit in 8 bits
    """
    word, used = 0, 0
    for value, width in fields:
        if width <= 0 or used + width > WORD_BITS:
            raise ValueError("fields overflow a 256-bit word")
        if not 0 <= value < (1 << width):
            raise ValueError(f"value {value} does not fit in {width} bits")
        word = shl(width, word) | value
        used += width
    return word


def unpack_field(word, offset, width):
    """Extract the ``width``-bit field at bit ``offset`` using SHR + mask.

    >>> word = pack_fields([(0xAB, 8), (0xCD, 8)])
    >>> hex(unpack_field(word, 8, 8)), hex(unpack_field(word, 0, 8))
    ('0xab', '0xcd')
    >>> unpack_field(word, 0, 16) == word
    True
    """
    if width <= 0 or offset < 0 or offset + width > WORD_BITS:
        raise ValueError("field outside the word")
    return shr(offset, word) & ((1 << width) - 1)


class InvalidOpcode(Exception):
    """Raised when a shift opcode runs before Constantinople."""


class StackMachine:
    """Tiny stack machine: PUSH1/PUSH32, SHL/SHR/SAR, ADD, POP, STOP.

    Shift opcodes are fork-gated: before Constantinople (``fork`` is
    "byzantium" or earlier) executing one raises InvalidOpcode, exactly
    as 0x1b/0x1c/0x1d were unassigned bytes back then.

    >>> vm = StackMachine()
    >>> vm.run(bytes([0x60, 1, 0x60, 8, SHL_OPCODE]))  # 1 << 8
    [256]
    >>> vm.gas_used
    9
    >>> StackMachine(fork="byzantium").run(bytes([0x60, 1, 0x60, 8, 0x1B]))
    Traceback (most recent call last):
    ...
    eip145.InvalidOpcode: 0x1b not available before Constantinople
    """

    FORKS = ("frontier", "homestead", "byzantium", "constantinople",
             "istanbul", "berlin", "london", "shanghai", "cancun")

    def __init__(self, fork="cancun"):
        if fork not in self.FORKS:
            raise ValueError(f"unknown fork: {fork!r}")
        self.fork = fork
        self.stack = []
        self.gas_used = 0

    @property
    def shifts_available(self):
        return self.FORKS.index(self.fork) >= self.FORKS.index("constantinople")

    def run(self, code):
        """Execute bytecode, return the final stack (bottom first)."""
        pc = 0
        while pc < len(code):
            op = code[pc]
            pc += 1
            if op == 0x00:  # STOP
                break
            elif op == 0x60:  # PUSH1
                self._charge(3)
                self.stack.append(code[pc])
                pc += 1
            elif op == 0x7F:  # PUSH32
                self._charge(3)
                self.stack.append(int.from_bytes(code[pc:pc + 32], "big"))
                pc += 32
            elif op in (SHL_OPCODE, SHR_OPCODE, SAR_OPCODE):
                if not self.shifts_available:
                    raise InvalidOpcode(
                        f"0x{op:02x} not available before Constantinople")
                self._charge(SHIFT_GAS)
                shift_amount = self.stack.pop()  # shift is on top
                value = self.stack.pop()
                name = {SHL_OPCODE: "SHL", SHR_OPCODE: "SHR",
                        SAR_OPCODE: "SAR"}[op]
                self.stack.append(shift(name, shift_amount, value))
            elif op == 0x01:  # ADD
                self._charge(3)
                self.stack.append((self.stack.pop() + self.stack.pop()) & MASK)
            elif op == 0x50:  # POP
                self._charge(2)
                self.stack.pop()
            else:
                raise InvalidOpcode(f"unsupported opcode 0x{op:02x}")
        return list(self.stack)

    def _charge(self, gas):
        self.gas_used += gas


def _demo():
    print("EIP-145 shifts (Constantinople, 3 gas each)")
    print(f"  1 << 8            = {shl(8, 1)}")
    print(f"  0xFF >> 4 (SHR)   = {shr(4, 0xFF)}")
    print(f"  -16 >> 1 (SAR)    = {to_signed(sar(1, from_signed(-16)))}")
    print(f"  -1 >> 1000 (SAR)  = {to_signed(sar(1000, from_signed(-1)))}")
    print(f"  old way (EXP+MUL) = {legacy_shift_gas('SHL', 8)} gas "
          f"vs SHL {SHIFT_GAS} gas (saves {gas_saved('SHL', 8)})")
    word = pack_fields([(0xAB, 8), (0xCD, 8), (42, 16)])
    print(f"  packed slot       = {word:#x}")


if __name__ == "__main__":
    _demo()
