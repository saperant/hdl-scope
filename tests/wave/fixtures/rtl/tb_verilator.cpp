#include "Vtop.h"
#include "verilated.h"
#include "verilated_fst_c.h"
int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    Verilated::traceEverOn(true);
    Vtop top;
    VerilatedFstC fst;
    top.trace(&fst, 99);
    fst.open("verilator.fst");
    top.rst = 1;
    vluint64_t t = 0;  // ps; clock period 10 ns as in tb.sv
    for (int half = 0; half < 2 * 62 + 1; half++) {
        top.clk = half & 1;
        if (half == 5) top.rst = 0;  // released after the second rising edge, as in tb.sv
        top.eval();
        fst.dump(t);
        t += 5000;
    }
    fst.close();
    return 0;
}
