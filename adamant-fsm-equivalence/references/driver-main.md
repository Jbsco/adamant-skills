# The driver main

`fsm_product_check.py --exec` and `linear_check.py --exec` talk to any program over stdin and
stdout, one command per line. For an Adamant unit the natural driver is a small Ada main
built on the host with `gnatmake` against the logic package with the machine's pure
functions. That is the shape `adamant-spark-logic-packages` produces: `Next_State (State,
Event)` and `Output (State, Event)` beside the component, or one `Step` procedure. The component body
itself stays untouched; the driver exercises the same package the component calls.

## Protocol

```
reset          -> <state_token>
step <x>       -> <y> <state_token>
eval <x>       -> <y>                (linear_check only)
```

`<x>` and `<y>` are decimal integers over the specification's input and output bit widths.
The token is any string without spaces that identifies the implementation's state: an
enumeration image or a record image with spaces removed. The checker replays traces from
reset, so the driver keeps its state in a variable and never needs to set it directly.

## Template

```ada
with Ada.Text_IO; use Ada.Text_IO;
with <Logic_Package>; use <Logic_Package>;

procedure Driver is
   State : State_Type := Reset_State;
   function Trim (S : String) return String is (S (S'First + (if S (S'First) = ' ' then 1 else 0) .. S'Last));
begin
   loop
      declare
         Line : constant String := Get_Line;
      begin
         if Line = "reset" then
            State := Reset_State;
            Put_Line (Trim (State'Image));
         elsif Line'Length > 5 and then Line (Line'First .. Line'First + 4) = "step " then
            declare
               X : constant Natural := Natural'Value (Line (Line'First + 5 .. Line'Last));
               Y : constant Natural := Output_Code (State, X);
            begin
               State := Next_State (State, X);
               Put_Line (Trim (Y'Image) & " " & Trim (State'Image));
            end;
         elsif Line'Length > 5 and then Line (Line'First .. Line'First + 4) = "eval " then
            Put_Line (Trim (Natural'Image (Function_Under_Test (Natural'Value (Line (Line'First + 5 .. Line'Last))))));
         end if;
      end;
   end loop;
exception
   when End_Error => null;
end Driver;
```

`Output_Code` and the input decoding are the two places to adapt. Map the specification's
integer input to the package's enumeration (`Event_Type'Val (X)` when the encodings agree,
a small `case` otherwise). Pack the package's outputs into one integer in the
specification's bit order. Keep those two conversions in the driver, not in the package.

## Build and run

```bash
gnatmake -q -gnat2022 -I<logic_package_dir> -D obj driver.adb
python3 scripts/fsm_product_check.py --spec spec_<machine>.py --exec ./driver
python3 scripts/linear_check.py --n-in 24 --n-out 16 --exec ./driver
```

A host build is enough: the check is about the logic, and the same package compiles for the
target. If the package depends on generated enumeration specs, put their directory on the
`-I` path; the generated `*_enums.ads` files are plain Ada.
