module top (input logic clk, input logic rst, output logic [7:0] sum, output logic sum_valid);
    logic [7:0] cnt_q;
    logic [3:0] tick_q;  // free running: paces the source and the sink
    logic in_valid, in_ready, in_last, out_ready;

    // A source: counts 1, 2, 3, ... and marks every fourth item last.
    always_ff @(posedge clk)
        if (rst) begin
            cnt_q <= 8'd1;
            tick_q <= '0;
        end else begin
            tick_q <= tick_q + 4'd1;
            if (in_valid && in_ready) cnt_q <= cnt_q + 8'd1;
        end

    assign in_valid = !rst && tick_q[2:0] != 3'd7;  // a gap every eighth cycle
    assign in_last = cnt_q[1:0] == 2'd0;
    assign out_ready = tick_q[1:0] != 2'd0;  // the sink stalls one cycle in four

    acc #(.W(8)) u_acc (
        .clk, .rst, .in_valid, .in_ready, .in_data(cnt_q), .in_last,
        .out_valid(sum_valid), .out_ready, .out_data(sum));
endmodule
