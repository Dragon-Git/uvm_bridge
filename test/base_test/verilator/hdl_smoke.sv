// VPI backdoor smoke test: check/deposit/read, force/release, 64-bit and
// unpacked-array elements via uvm_hdl_vpi.c.
module top;
    import "DPI-C" function int uvm_hdl_check_path(string path);
    import "DPI-C" function int uvm_hdl_read(string path, output logic [63:0] value);
    import "DPI-C" function int uvm_hdl_deposit(string path, input logic [63:0] value);
    import "DPI-C" function int uvm_hdl_force(string path, input logic [63:0] value);
    import "DPI-C" function int uvm_hdl_release(string path);
    import "DPI-C" function int uvm_hdl_release_and_read(string path, output logic [63:0] value);

    // public_flat_rw signals
    logic [31:0] dpi_vec_test /*verilator public_flat_rw*/ = 32'hBABABABA;
    logic [63:0] wide_vec    /*verilator public_flat_rw*/ = 64'h0123_4567_89AB_CDEF;
    logic [7:0]  mem_arr [0:3] /*verilator public_flat_rw*/;

    // forceable signal
    logic [31:0] dpi_force_test /*verilator public_flat_rw*/ /*verilator forceable*/ = 32'h0000_0000;

    initial begin
        logic [63:0] value;
        int          rc;
        int          i;

        for (i = 0; i < 4; i++) mem_arr[i] = 8'h00;
        value = 64'h0;

        // ---- 场景 1：check -> deposit -> read 闭环 ----
        rc = uvm_hdl_check_path("top.dpi_vec_test");
        $display("check_path rc=%0d", rc);
        if (rc != 1) $fatal(1, "check_path dpi_vec_test failed");

        rc = uvm_hdl_read("top.dpi_vec_test", value);
        $display("BEFORE read=0x%h rc=%0d", value[31:0], rc);
        if (rc != 1 || value[31:0] != 32'hBABABABA) $fatal(1, "before read failed");

        rc = uvm_hdl_deposit("top.dpi_vec_test", 64'h0000_0000_DEAD_DEAD);
        $display("deposit rc=%0d", rc);
        if (rc != 1) $fatal(1, "deposit failed");

        rc = uvm_hdl_read("top.dpi_vec_test", value);
        $display("AFTER  u_dut.dpi_vec_test=0x%h rc=%0d", value[31:0], rc);
        if (rc != 1 || value[31:0] != 32'hDEAD_DEAD) $fatal(1, "backdoor write did not take effect");

        // ---- 场景 3：宽信号 64bit ----
        rc = uvm_hdl_deposit("top.wide_vec", 64'hA5A5_5A5A_1234_5678);
        $display("wide deposit rc=%0d", rc);
        if (rc != 1) $fatal(1, "wide deposit failed");
        rc = uvm_hdl_read("top.wide_vec", value);
        $display("wide read=0x%h rc=%0d", value, rc);
        if (rc != 1 || value != 64'hA5A5_5A5A_1234_5678) $fatal(1, "wide read mismatch");

        // ---- 场景 4：unpacked 数组逐元素 ----
        rc = uvm_hdl_deposit("top.mem_arr[2]", 64'h0000_0000_0000_00CD);
        $display("mem_arr[2] deposit rc=%0d", rc);
        if (rc != 1) $fatal(1, "mem_arr deposit failed");
        rc = uvm_hdl_read("top.mem_arr[2]", value);
        $display("mem_arr[2] read=0x%h rc=%0d", value[7:0], rc);
        if (rc != 1 || value[7:0] != 8'hCD) $fatal(1, "mem_arr read mismatch");

        // ---- 场景 2：forceable 信号的 force / release ----
        rc = uvm_hdl_force("top.dpi_force_test", 64'h0000_0000_CAFE_BABE);
        $display("force rc=%0d", rc);
        if (rc != 1) $fatal(1, "force failed");
        rc = uvm_hdl_read("top.dpi_force_test", value);
        $display("force read=0x%h rc=%0d", value[31:0], rc);
        if (rc != 1 || value[31:0] != 32'hCAFE_BABE) $fatal(1, "force read mismatch");

        rc = uvm_hdl_release("top.dpi_force_test");
        $display("release rc=%0d", rc);
        if (rc != 1) $fatal(1, "release failed");

        rc = uvm_hdl_release_and_read("top.dpi_force_test", value);
        $display("release_and_read=0x%h rc=%0d", value[31:0], rc);
        if (rc != 1) $fatal(1, "release_and_read failed");

        // 未命中路径返回 0（不抛异常）。
        rc = uvm_hdl_check_path("top.no_such_signal");
        $display("check_path miss rc=%0d", rc);
        if (rc != 0) $fatal(1, "check_path miss should return 0");

        // 复用 sim_runner._verdict 的完成标记。
        $display("所有新增API测试完成");
        $finish;
    end
endmodule
