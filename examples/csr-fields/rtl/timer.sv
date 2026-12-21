// A timer with one control register on a simple write bus. The register is a packed
// struct; the bus writes it field by field.
package timer_pkg;
    typedef enum logic [1:0] {OneShot, Periodic, Capture, Off} mode_e;
    typedef struct packed {
        logic [3:0] prescale;   // [15:12]
        mode_e      mode;       // [11:10]
        logic [1:0] rsvd;       // [9:8]
        logic [5:0] threshold;  // [7:2]
        logic       irq_en;     // [1]
        logic       enable;     // [0]
    } ctrl_t;
    localparam logic [3:0] CtrlAddr = 4'h0;
endpackage

module timer import timer_pkg::*; (
    input  logic        clk,
    input  logic        rst,
    input  logic        wr_en,
    input  logic [3:0]  addr,
    input  logic [15:0] wdata,
    output logic        irq
);
    ctrl_t      ctrl_q;
    logic [5:0] count_q;

    always_ff @(posedge clk)
        if (rst) begin
            ctrl_q <= '0;
        end else if (wr_en && addr == CtrlAddr) begin
            ctrl_q.prescale <= wdata[15:12];
            ctrl_q.mode <= mode_e'(wdata[11:10]);
`ifdef BUG  // the slice is off by one bit
            ctrl_q.threshold <= wdata[8:3];
`else
            ctrl_q.threshold <= wdata[7:2];
`endif
            ctrl_q.irq_en <= wdata[1];
            ctrl_q.enable <= wdata[0];
        end

    always_ff @(posedge clk)
        if (rst || !ctrl_q.enable) count_q <= '0;
        else if (count_q == ctrl_q.threshold) count_q <= '0;
        else count_q <= count_q + 6'd1;

    assign irq = ctrl_q.enable && ctrl_q.irq_en && count_q == ctrl_q.threshold;
endmodule
