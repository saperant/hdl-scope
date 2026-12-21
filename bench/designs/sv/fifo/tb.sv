`timescale 1ns/1ps
// The sink must see 1, 2, 3, ... in order: the first mismatch is the failure.
module tb;
    logic clk = 0, rst = 1;
    logic [7:0] data;
    logic valid;
    logic [7:0] expect_q;
    top dut (.clk, .rst, .data, .valid);
    always #5 clk = ~clk;
    initial begin
        $dumpfile("sim.vcd");
        $dumpvars(0, tb);
        expect_q = 8'd1;
        repeat (2) @(posedge clk);
        rst <= 0;
        repeat (200) @(posedge clk);
        $display("PASS");
        $finish;
    end
    always @(posedge clk)
        if (!rst && valid && dut.out_ready) begin
            if (data !== expect_q) begin
                $display("FAIL time=%0t signal=top.data expected=%0d got=%0d", $time, expect_q,
                         data);
                #1 $finish;
            end
            expect_q <= expect_q + 8'd1;
        end
endmodule
