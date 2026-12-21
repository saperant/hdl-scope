// An accumulator behind a ready/valid input: sums items, emits the sum on `last`.
module acc #(parameter int W = 8) (
    input  logic         clk,
    input  logic         rst,
    input  logic         in_valid,
    output logic         in_ready,
    input  logic [W-1:0] in_data,
    input  logic         in_last,
    output logic         out_valid,
    input  logic         out_ready,
    output logic [W-1:0] out_data
);
    typedef enum logic [1:0] {IDLE, SUM, EMIT} state_e;
    state_e state_q;
    logic [W-1:0] acc_q;

    assign in_ready = state_q != EMIT;
    assign out_valid = state_q == EMIT;
    assign out_data = acc_q;

    always_ff @(posedge clk) begin
        if (rst) begin
            state_q <= IDLE;
            acc_q <= '0;
        end else begin
            case (state_q)
                IDLE, SUM: if (in_valid) begin
`ifdef MUTANT  // a design bug for diff's tests: bit 1 of item 7 is dropped
                    acc_q <= (state_q == IDLE ? '0 : acc_q) + (in_data == 8'd7 ? in_data & ~8'd2
                                                                              : in_data);
`else
                    acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;
`endif
                    state_q <= in_last ? EMIT : SUM;
                end
                EMIT: if (out_ready) state_q <= IDLE;
                default: state_q <= IDLE;
            endcase
        end
    end
endmodule
