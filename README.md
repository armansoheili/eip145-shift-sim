# eip145-shift-sim

A tiny, dependency-free Python simulator of **EIP-145** — the bitwise
shift instructions added to the EVM in Constantinople.

Before EIP-145 there were no shift opcodes: `x << n` was spelled
`x * 2**n` and `x >> n` was `x / 2**n`, paying for an `EXP` (at least
60 gas) plus a `MUL`/`DIV` every time. EIP-145 added three opcodes at
G_verylow = 3 gas each:

| Opcode | Byte | Meaning |
|--------|------|---------|
| `SHL`  | 0x1b | logical shift left |
| `SHR`  | 0x1c | logical shift right (zeros enter from the top) |
| `SAR`  | 0x1d | arithmetic shift right (sign bit is replicated) |

The shift amount sits on top of the stack, the value below it:
`PUSH1 value PUSH1 shift SHL` computes `value << shift`.

## Semantics modelled

- 256-bit words; shift amounts are full words too.
- Shift ≥ 256: `SHL`/`SHR` give 0; `SAR` gives 0 for non-negative
  values and 2²⁵⁶−1 (−1) for negative ones.
- `SHL` drops bits that fall off the top (arithmetic mod 2²⁵⁶).
- `SAR` is two's-complement arithmetic shift, rounding toward
  negative infinity (`-15 >> 1 == -8`).
- The pre-Constantinople `EXP` + `MUL`/`DIV`/`SDIV` workaround cost
  (≥ 65 gas vs 3), via `legacy_shift_gas()` / `gas_saved()`.
- Packed-slot helpers `pack_fields()` / `unpack_field()` built on
  `SHL`/`SHR`, the classic use case.
- A tiny stack machine (`PUSH1`/`PUSH32`, `SHL`/`SHR`/`SAR`, `ADD`,
  `POP`, `STOP`) with fork gating: shift opcodes raise
  `InvalidOpcode` before Constantinople.

## Usage

```bash
python3 eip145.py                 # small demo
python3 -m doctest eip145.py -v   # run the test suite (doctests)
```

```python
from eip145 import shl, shr, sar, from_signed, to_signed

shl(8, 1)                          # 256
shr(4, 0xFF)                       # 15
to_signed(sar(1, from_signed(-16)))  # -8
sar(1000, from_signed(-1))         # 2**256 - 1  (sign fills the word)
```

Educational model only — not for production use.
