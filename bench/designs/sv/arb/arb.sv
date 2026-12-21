// A round-robin arbiter over N requesters: the grant goes to the first requester after the
// one granted last, and is held while that requester keeps its request.
module arb #(parameter int N = 4) (
    input  logic         clk,
    input  logic         rst,
    input  logic [N-1:0] req,
    output logic [N-1:0] gnt
);
    logic [N-1:0] gnt_q;
    logic [$clog2(N)-1:0] last_q;
    logic [N-1:0] next;

    always_comb begin
        next = '0;
        if (gnt_q != '0 && (req & gnt_q) != '0) next = gnt_q;  // hold
        else
            for (int k = 1; k <= N; k++)
                if (next == '0 && req[(last_q + k) % N]) next[(last_q + k) % N] = 1'b1;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            gnt_q <= '0;
            last_q <= N - 1;
        end else begin
            gnt_q <= next;
            for (int k = 0; k < N; k++)
                if (next[k]) last_q <= k;
        end
    end

    assign gnt = gnt_q;
endmodule
