// Four requesters driven by an LFSR: each holds its request for a few cycles.
module top (input logic clk, input logic rst, output logic [3:0] gnt);
    logic [7:0] lfsr_q;
    logic [3:0] req;

    always_ff @(posedge clk)
        if (rst) lfsr_q <= 8'h5a;
        else lfsr_q <= {lfsr_q[6:0], lfsr_q[7] ^ lfsr_q[5] ^ lfsr_q[4] ^ lfsr_q[3]};

    assign req = lfsr_q[7:4] | lfsr_q[3:0];

    arb #(.N(4)) u_arb (.clk, .rst, .req, .gnt);
endmodule
