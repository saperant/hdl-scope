`timescale 1ns/1ps
// A reference model watches the items going in and checks each sum coming out.
module tb;
    logic clk = 0, rst = 1;
    logic [7:0] sum;
    logic sum_valid;
    logic [7:0] model_q, expect_q [$];
    top dut (.clk, .rst, .sum, .sum_valid);
    always #5 clk = ~clk;
    initial begin
        $dumpfile("sim.vcd");
        $dumpvars(0, tb);
        model_q = 0;
        repeat (2) @(posedge clk);
        rst <= 0;
        repeat (200) @(posedge clk);
        $display("PASS");
        $finish;
    end
    always @(posedge clk)
        if (!rst) begin
            if (dut.in_valid && dut.in_ready) begin
                if (dut.in_last) begin
                    expect_q.push_back(model_q + dut.cnt_q);
                    model_q <= 0;
                end else model_q <= model_q + dut.cnt_q;
            end
            if (sum_valid && dut.out_ready) begin
                if (expect_q.size() == 0 || sum !== expect_q[0]) begin
                    $display("FAIL time=%0t signal=top.sum expected=%0d got=%0d", $time,
                             expect_q.size() ? expect_q[0] : 8'hx, sum);
                    #1 $finish;
                end
                void'(expect_q.pop_front());
            end
        end
endmodule
