// A source that counts 1, 2, 3, ... into the FIFO and a sink that drains it, both paced by a
// free-running tick so that the FIFO fills and empties.
module top (input logic clk, input logic rst, output logic [7:0] data, output logic valid);
    logic [7:0] src_q;
    logic [4:0] tick_q;
    logic in_valid, in_ready, out_ready;

    always_ff @(posedge clk)
        if (rst) begin
            src_q <= 8'd1;
            tick_q <= '0;
        end else begin
            tick_q <= tick_q + 5'd1;
            if (in_valid && in_ready) src_q <= src_q + 8'd1;
        end

    assign in_valid = !rst && tick_q[1:0] != 2'd3;     // a gap every fourth cycle
    assign out_ready = tick_q[4:3] != 2'd1;           // the sink stalls in bursts

    fifo #(.W(8), .DEPTH(4)) u_fifo (
        .clk, .rst, .in_valid, .in_ready, .in_data(src_q),
        .out_valid(valid), .out_ready, .out_data(data));
endmodule
