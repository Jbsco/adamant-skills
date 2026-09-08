---
name: adamant-implementation-metrics
description: Measure what an Adamant unit or a change to it costs on the target beyond a passing build, for two variants side by side. Covers object text and rodata, bytes added to a linked image, static instruction count, proof status and exhaustive-check status. Use when reviewing a change that claims a size or performance benefit, when choosing between implementation forms of a function, or when a merge decision depends on binary size.
---

# Implementation Metrics

A green build and a passing test say that a change works. They do not say what it costs in
the image, whether its contracts still prove, or whether a smaller form exists. This skill
gives an agent the measurements a reviewer needs to decide, taken with the project's own
cross toolchain inside the project container, and the reading rules for each number.

## Quick Start

```bash
# object text and rodata of two variants of a unit, production flags, inside the container
python3 scripts/adamant_implementation_metrics.py sizes <dir_a> <dir_b> --profile production

# bytes each variant adds to a linked image (each dir has main.adb and baseline_main.adb)
python3 scripts/adamant_implementation_metrics.py image <dir_a> <dir_b> --profile production

# one report: sizes, image deltas, instruction counts, and gnatprove totals if present
python3 scripts/adamant_implementation_metrics.py compare <dir_a> <dir_b> --json metrics.json
```

Each `<dir>` contains one unit (its `.ads`/`.adb` and the specs it depends on, such as the
generated `<pkg>_enums.ads`). The script streams the directory to `/tmp` inside the
container through `admt env exec`, compiles with the cross compiler and the runtime it
finds beside it, and sizes with the cross `size`. Nothing in the mounted repositories is
built or modified. Pin the project first: `admt env use <project>`.

## Measurements

| number | how | what it decides |
|---|---|---|
| object text / rodata | `<prefix>gcc -c` at the profile flags, `size -A` | first look; rodata includes constants the linker may drop later |
| image delta text / rodata | link `main.adb` (calls the unit on volatile inputs) and `baseline_main.adb` (same declarations, a constant and one compare) with the embedded runtime and `-Wl,--gc-sections`; subtract | what the unit costs in flight |
| static instructions | text / 4, exact only with fixed 4-byte instructions (RV32 without the C extension); elsewhere count lines of the cross `objdump -d` | an upper bound on any path; a straight-line body executes nearly all of it |
| proof status | `gnatprove.out` totals under the unit's build directory after `admt prove` | whether contracts still prove; 0 unproved is the bar for a logic package |
| exhaustive check | the unit's enumeration test (`rows checked: N, failures: 0`) | equality with the stated table on every input |

Cycles are not on the list because this skill cannot measure them. A per-call cycle number
comes from the project's Renode image; write "not measured" rather than infer it from
instruction counts.

## Procedure

1. Identify the unit and the two variants (branch A against branch B, or two forms of one
   function). Put each in its own directory with the specs it needs. If a variant is a
   generated logic package, include its enums spec.
2. Write `main.adb` and `baseline_main.adb` for the image delta. Inputs are `Volatile`
   variables initialized to a literal; the result goes to a `Volatile` sink; the baseline
   assigns a constant and compares one input so the compiler keeps the declarations. Add
   `use all type <Enum>.E;` for every enumeration the mains compare, because the `=`
   operator is otherwise not visible.
3. Run `sizes` and `image` at the project's production profile. Run the safe profile as
   well when the project ships a `-gnatp` posture; contracts without an assertion-policy
   block execute under `-gnata` and inflate the production number.
4. Collect proof status: run `admt prove` on the unit's directory, then `proof <dir>` to
   read the totals. Report unproved checks by count, never "proves" without the count.
5. Report a table with the flag set named in the caption, the container's compiler
   version, and the delta per variant. Object numbers and image numbers in separate
   columns; they disagree whenever a constant table is involved.
6. Decide in the order the project's merge rule sets. Where it ranks binary size first,
   decide by image delta, then proof status, then instruction count. A speed claim without
   a cycle measurement does not justify a larger image.

## Reading the numbers

- Rodata of a package that keeps a specification table as a constant includes that table
  in the object; `--gc-sections` drops it from the image when nothing reads it at run time.
  Judge on the image.
- Image deltas compare across variants of one unit because the baseline is the same. A
  small negative rodata delta means the baseline main's own constants outweighed the
  unit's; it is not a saving.
- Case ladders execute one arm, so their instruction count is an upper bound on any path.
  Bit-mask and gate bodies execute nearly all their instructions on every call.
- Measured once for decision tables of 6 to 256 rows on a 32-bit RISC-V target at `-Os`
  (`references/method-notes.md`). Constant-array lookup is the smallest code when the table
  already exists as data. Otherwise a bit-packed body (one 32-bit mask per output bit) is
  the smallest form in the image. Hand-written case ladders and compare chains come within
  tens of bytes of it. Gate-network bodies cost 1.6 to 2.2 times the packed body, and
  case-split bodies never beat it.
- Hand-written bodies prove under a generated table specification with no image bytes
  added, so a proof can be adopted before any body change.

## Checklist

- [ ] Project pinned (`admt env use <project>`); container running.
- [ ] Both variants in their own directories with every spec they need.
- [ ] Mains have volatile inputs, a volatile sink, and `use all type` for compared enums.
- [ ] Production profile measured; safe profile too where the project ships one.
- [ ] Proof totals read from `gnatprove.out`, unproved count stated.
- [ ] Report names flags, compiler, and gives object and image columns separately.
- [ ] Decision stated against the project's merge rule.

## Common Errors

- Concluding from object sizes alone: a 256-entry table shows as 256 rodata bytes in the
  object of every variant that declares it and disappears from the image. Measure the link.
- Mains without `Volatile`: the compiler folds the call and the delta measures nothing.
- Baseline main without the compare: the declarations are dropped and the delta grows by
  their size.
- Comparing variants measured under different flag sets or different runtimes: the script
  prints both; keep them in the report.
- Reading `remu` or a multiply-shift sequence in a disassembly as a cycle count: it is a
  divide at `-Os` and a multiply sequence at `-O2`, and its cost is a Renode measurement.
- Contracts without the assertion-policy block under `-gnata`: quantified postconditions
  execute in flight and multiply the unit's size; add the block or measure with it stated.

## References

- `references/method-notes.md`: the measurement method, the mains pattern, the profiles,
  and the measured relative costs of implementation forms.
- `scripts/adamant_implementation_metrics.py`: the tool; `--help` lists the options.
