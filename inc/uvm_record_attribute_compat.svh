// Pre-include shim for UVM 1.1b / 1.1c on simulators without a vendor
// transaction-recording backend (notably Verilator).
//
// Those two releases call `uvm_record_attribute from
// src/tlm2/uvm_tlm2_generic_payload.svh unconditionally, but define the macro
// only inside `ifdef QUESTA / VCS / INCA.  Verilator defines none of them, so
// elaboration stops at
//
//   %Error: ... Define or directive not defined: '`uvm_record_attribute'
//
// UVM 1.1d and 1.2 fix this themselves by adding an `else` branch (1.2 records
// through uvm_recorder::record_generic), which is why this file must only be
// passed for the two affected releases -- overlaying an empty macro on 1.2
// would silently disable transaction recording there.
//
// Passed as the first source file on the Verilator command line, before
// uvm_pkg.sv, so the definition is visible when uvm_object_defines.svh is
// expanded.

`ifndef QUESTA
  `ifndef VCS
    `ifndef INCA
      `define uvm_record_attribute(TR_HANDLE,NAME,VALUE)
    `endif
  `endif
`endif
