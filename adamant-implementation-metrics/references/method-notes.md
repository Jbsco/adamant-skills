# Method notes: measuring an implementation on the target

## The two size numbers

Object sizes come from `<target>-gcc -c` at the project's flags followed by `size -A`: text
is code, rodata is constants. A package that keeps its specification as a constant array
(a decision table, a validity matrix) has that array in rodata whether or not any code
reads it at run time. The framework links with `-ffunction-sections -fdata-sections` and
`-Wl,--gc-sections`, so an unreferenced constant leaves the image. The image delta is
therefore the number to decide by, and it is taken as the difference between two links:

- `main.adb`: declares each input as a `Volatile` variable initialized to a literal, calls
  the unit, and stores the result in a `Volatile` sink.
- `baseline_main.adb`: the same declarations, a constant stored in the sink, and one compare
  of an input so the compiler keeps the declarations.

The difference (text and rodata, `.text*`, `.rodata*`, `.srodata*`) is what the unit costs
in an image. Deltas compare across variants of one unit because the baseline is shared; a
small negative rodata delta means the baseline's constants outweighed the unit's and is
not a saving. The mains need `use all type <Enum>.E;` for every enumeration they compare.

## Profiles

`production` is the framework's bareboard production posture at the target's `-Os`
(`-gnato -gnata -gnatn -gnatVdcf`). `safe` is `-Os -gnatp`. `o2` shows how a number moves
with the optimizer: a `mod 10` is `li; remu; seqz` at `-Os` and a multiply-shift sequence
at `-O2`. Common flags name the ISA, ABI and section flags. Contracts
without an `Assertion_Policy (... => Ignore)` block execute under `-gnata`; a quantified
postcondition can multiply a unit's size several times, so a unit with proof-only
contracts must have the block, and the report must say which posture it measured.

## Static instruction count

Text divided by 4, which is exact only on a target with fixed 4-byte instructions, such as
RV32 without the C extension. The script's `instructions` column assumes that. On a target
with compressed or Thumb instructions, count the instruction lines of the cross
`objdump -d` instead. For a straight-line
body (a bit-mask lookup, a gate network) the count is close to the executed path; for a
case ladder it is an upper bound on any path. Cycles per call are a Renode measurement
and are reported as "not measured" when they were not.

## Relative costs of implementation forms, measured once

Decision tables of 6 to 256 rows over enumerations, a 32-bit RISC-V soft-core target,
production profile, image deltas:

- Constant-array lookup is the smallest code when the table already exists as data
  (tens of bytes of code plus the table).
- Bit-packed bodies are the smallest form in the image for every table measured, including
  the 256-row one, because the masks replace the table. Such a body has one 32-bit mask
  constant per output bit, indexed by the concatenated input code and read with a shift and
  an `and`.
- Hand-written case ladders and compare chains are within 16 to 80 bytes of the packed
  body.
- Gate-network bodies cost 1.6 to 2.2 times the packed body; about 13 bytes per gate plus
  bit extraction and result assembly.
- Case-split (staged) bodies, one arm per value of one input, never beat the whole packed
  body; dispatch and result assembly cost more than the smaller arms save.
- Hand-written bodies proved as they were under a generated table specification
  (`Spec_Table` constant, gold postcondition, policy block) with identical image text, so a
  proof can be adopted on existing code before any body change.

Use these as expectations to check a measurement against, not as substitutes for it.

## Reporting

One table per profile: unit, variant, object text, object rodata, image text delta, image
rodata delta, image sum, static instructions, proof totals with the unproved count. Name
the compiler version and runtime the script printed. State the decision against the
project's merge rule. Where that rule ranks binary size first, the order is image bytes,
proof status, then instruction count. A speed claim without a cycle measurement does not
justify a larger image.
