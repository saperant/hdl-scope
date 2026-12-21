`timescale 1ns/1ps
module tb;
    logic clk = 0, rst = 1, wr_en = 0, irq;
    logic [3:0] addr = '0;
    logic [15:0] wdata = '0;
    timer dut (.clk, .rst, .wr_en, .addr, .wdata, .irq);
    always #5 clk = ~clk;
    initial begin
        $dumpfile("run.vcd");
        $dumpvars(0, tb);
        repeat (2) @(posedge clk);
        rst <= 0;
        @(posedge clk);
        // CTRL: prescale 0, mode Periodic, threshold 5, irq_en 1, enable 1
        wr_en <= 1; addr <= 4'h0; wdata <= 16'h0417;
        @(posedge clk);
        wr_en <= 0;
        repeat (24) @(posedge clk);
        $finish;
    end
endmodule
