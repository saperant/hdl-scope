`timescale 1ns/1ps
module m(input logic clk);
  logic [7:0] mem [0:3];
  genvar g;
  for (g = 0; g < 2; g++) begin : gen
    logic [3:0] p;
    always_ff @(posedge clk) p <= p + 1;
  end
  initial for (int i = 0; i < 4; i++) mem[i] = i * 3;
  always_ff @(posedge clk) mem[1] <= mem[1] + 1;
endmodule
module tb; logic clk = 0; always #5 clk = ~clk; m dut(.clk);
  initial begin $dumpfile("d.vcd"); $dumpvars(0, tb); for (int i=0;i<4;i++) $dumpvars(0, dut.mem[i]); #100 $finish; end
endmodule
