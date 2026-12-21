`timescale 1ns/1ps
module tb;
    logic clk_fast = 0, clk_bus = 0, rst_fast_n = 0, rst_bus_n = 0, evt = 0, clear = 0;
    logic [7:0] count;
    logic overflow;
    evt_cdc dut (.clk_fast, .rst_fast_n, .clk_bus, .rst_bus_n, .evt_i(evt), .clear_i(clear),
                 .count_o(count), .overflow_o(overflow));
    always #2 clk_fast = ~clk_fast;    // 250 MHz
    always #7 clk_bus = ~clk_bus;      // ~71 MHz
    initial begin
        $dumpfile("run.vcd");
        $dumpvars(0, tb);
        #20 rst_fast_n = 1; rst_bus_n = 1;
        repeat (40) begin
            @(posedge clk_fast) evt <= ($random % 3) != 0;
        end
        @(posedge clk_bus) clear <= 1;
        @(posedge clk_bus) clear <= 0;
        repeat (30) @(posedge clk_fast) evt <= 1;
        evt <= 0;
        #60 $finish;
    end
endmodule
