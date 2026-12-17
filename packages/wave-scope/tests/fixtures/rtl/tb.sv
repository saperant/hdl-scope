`timescale 1ns/1ps
module tb;
    logic clk = 0, rst = 1;
    logic [7:0] sum;
    logic sum_valid;
    top dut (.clk, .rst, .sum, .sum_valid);
    always #5 clk = ~clk;
    initial begin
        $dumpfile("icarus.vcd");
        $dumpvars(0, tb);
`ifdef LATE_RESET  // a stimulus difference for diff's tests: reset released a cycle later
        repeat (3) @(posedge clk);
`else
        repeat (2) @(posedge clk);
`endif
        rst <= 0;
        repeat (60) @(posedge clk);
        $finish;
    end
endmodule
