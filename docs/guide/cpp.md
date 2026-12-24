# C++

[Back to the guide contents](../../CODELENS_GUIDE.md)

`.cpp`, `.cc` and `.cxx` files are parsed as C++ and get the same metrics, threshold breaches,
hotspots, baselines and PR check as C. This works for every kind of project: a compilation
database, IAR, Keil, STM32CubeIDE or a scanned folder. A project can hold C and C++ together.

- **What is measured:** free functions, methods (written inside or outside the class),
  constructors, destructors, conversions, namespace functions and templates. A template is measured
  once, not per instantiation. `= default` functions are left out.
- **Names:** functions carry their namespaces and classes, for example `drv::Uart::send`. Functions
  with C linkage keep their plain name, so calls between C and C++ files are followed. Overloads
  share a name; baselines number them (`#2`), and they share their callers.
- **Complexity:** a range-based `for` and each `catch` count as a branch, as do `and` and `or`. A lambda
  counts towards the function it is written in.
- **Dead code:** constructors, destructors, operators and virtual methods are never reported, because
  they run without a call by name.

## Coding standards

CERT C, BARR-C, Power of 10, the AUTOSAR C subset and the other C standards check C files only. Two things still apply
to C++ files:

- the `codelens` standard's text checks for passwords, keys and addresses (`SEC-1` to `SEC-4` and `SEC-6`)
- findings [imported](standards.md) from tools that know C++, such as clang-tidy and cppcheck

A header follows the files that include it: one that only C++ files include is not checked against the C standards.
In the compliance matrix a project without C files shows these guidelines as "not assessed". In a mixed
project the matrix covers the C files only.

## Limits

- Functions written in a header are not measured, as for C. Calls they make still count when looking for dead code.
- Code inside a template is analysed as written, so a call that depends on the template type is
  known only by its last name.
- `tool.clang_args` applies to both languages, except `-std=`: a C standard is used for C files only,
  and a C++ one for C++ files only.
- When headers are included by a path (`#include "json/value.h"`), a scanned folder needs
  `project.include_mode: used` or `project.include_dirs`.

> **Note:** Up to 0.31.0 a folder scan ignored C++ files, and a compilation database parsed them as
> C. Expect new findings on C++ files after updating. For a scanned folder, `"*.cpp"` (or `"*.cc"`,
> `"*.cxx"`) in `scope.exclude` leaves them out.
