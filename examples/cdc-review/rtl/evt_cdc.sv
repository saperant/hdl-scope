// Counts events in the fast sensor clock and reports the count in the slow bus clock.
module evt_cdc (
    input  logic       clk_fast,
    input  logic       rst_fast_n,
    input  logic       clk_bus,
    input  logic       rst_bus_n,
    input  logic       evt_i,       // one pulse per event, clk_fast
    input  logic       clear_i,     // clk_bus
    output logic [7:0] count_o,     // clk_bus
    output logic       overflow_o   // clk_bus
);
    logic       clear_q;                 // clk_bus
    logic       clr_meta_q, clr_sync_q;  // clear_q into clk_fast: two flops
    logic [7:0] cnt_q;                   // clk_fast
    logic       ovf_q;                   // clk_fast
    logic [7:0] count_q;                 // clk_bus, straight from cnt_q
    logic       ovf_bus_q;               // clk_bus, straight from ovf_q

    always_ff @(posedge clk_bus or negedge rst_bus_n)
        if (!rst_bus_n) clear_q <= 1'b0;
        else clear_q <= clear_i;

    always_ff @(posedge clk_fast or negedge rst_fast_n)
        if (!rst_fast_n) begin
            clr_meta_q <= 1'b0;
            clr_sync_q <= 1'b0;
        end else begin
            clr_meta_q <= clear_q;
            clr_sync_q <= clr_meta_q;
        end

    always_ff @(posedge clk_fast or negedge rst_fast_n)
        if (!rst_fast_n) begin
            cnt_q <= '0;
            ovf_q <= 1'b0;
        end else if (clr_sync_q) begin
            cnt_q <= '0;
            ovf_q <= 1'b0;
        end else if (evt_i) begin
            cnt_q <= cnt_q + 8'd1;
            ovf_q <= ovf_q | (cnt_q == 8'hff);
        end

    always_ff @(posedge clk_bus or negedge rst_bus_n)
        if (!rst_bus_n) begin
            count_q <= '0;
            ovf_bus_q <= 1'b0;
        end else begin
            count_q <= cnt_q;
            ovf_bus_q <= ovf_q & ~clear_q;
        end

    assign count_o = count_q;
    assign overflow_o = ovf_bus_q;
endmodule
