#include "Vbench.h"

int main(int argc, char **argv) {
    VerilatedContext ctx;
    ctx.commandArgs(argc, argv);
    Vbench bench(&ctx);
    bench.clk = 0;
    bench.eval();
    // Same 5 ns half-cycle as bench.sv. Only the timing build has a delay queue.
    for (int i = 1; i <= 190000 && !ctx.gotFinish(); ++i) {
        uint64_t edge = 5000ULL * i;
#ifdef STEP_DELAYS
        while (bench.eventsPending() && bench.nextTimeSlot() < edge) {
            ctx.time(bench.nextTimeSlot());
            bench.eval();
        }
#endif
        ctx.time(edge);
        bench.clk = !bench.clk;
        bench.eval();
    }
    bench.final();
    return ctx.gotFinish() ? 0 : 1;
}
