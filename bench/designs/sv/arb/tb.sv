`timescale 1ns/1ps
// A reference model of the arbiter checks the grant every cycle.
module tb;
    logic clk = 0, rst = 1;
    logic [3:0] gnt, model_gnt, nxt;
    int model_last;
    top dut (.clk, .rst, .gnt);
    always #5 clk = ~clk;
    initial begin
        $dumpfile("sim.vcd");
        $dumpvars(0, tb);
        repeat (2) @(posedge clk);
        rst <= 0;
        repeat (200) @(posedge clk);
        $display("PASS");
        $finish;
    end
    always @(posedge clk)
        if (rst) begin
            model_gnt <= 0;
            model_last <= 3;
        end else begin
            if (gnt !== model_gnt) begin
                $display("FAIL time=%0t signal=top.gnt expected=%0d got=%0d", $time, model_gnt,
                         gnt);
                #1 $finish;
            end
            nxt = 0;
            if (model_gnt != 0 && (dut.req & model_gnt) != 0) nxt = model_gnt;
            else
                for (int k = 1; k <= 4; k++)
                    if (nxt == 0 && dut.req[(model_last + k) % 4]) nxt[(model_last + k) % 4] = 1;
            model_gnt <= nxt;
            for (int k = 0; k < 4; k++) if (nxt[k]) model_last <= k;
        end
endmodule
