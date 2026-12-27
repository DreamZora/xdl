// Replay each actual ConvDmaSoc separately. No state survives the instance.
#include "VConvDmaSoc.h"
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <vector>

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    VerilatedContext context;
    context.threads(1);
    int count = std::stoi(argv[1]);
    std::ifstream source(argv[2]);
    int length = 0;
    source >> length;
    std::vector<uint64_t> ref(length), image(1024);
    for (auto &tap : ref) source >> tap;
    for (auto &word : image) source >> word;
    if (!source || length != 6937 || count < 2 || count > 2047) return 2;
    for (int i=0; i<count; ++i) {
        VConvDmaSoc dut(&context);
        dut.slot = i+1;
        dut.inject = 0;
        uint64_t previous = 0;
        int stop = length+count-1;
        for (int t=0; t<stop+1024; ++t) {
            bool scan = t >= stop;
            dut.rst = scan || t == 0;
            dut.scan = scan;
            dut.scan_addr = scan ? t-stop : 0;
            uint64_t after = scan ? image[t-stop] : ref[std::clamp(t-i, 0, length-1)];
            uint64_t before = scan ? after : previous;
            for (int phase=0; phase<2; ++phase) {
                dut.clk = phase;
                dut.eval();
                uint64_t expected = phase ? after : before;
                if ((phase || t) && dut.tap != expected) {
                    std::fprintf(stderr, "y%d sample %d phase %d expected %llu got %llu\n",
                                 i, t+1, phase, (unsigned long long) expected, (unsigned long long) dut.tap);
                    return 1;
                }
            }
            previous = after;
        }
        dut.final();
        std::printf("y%d slot=%d samples=%d\n", i, i+1, stop+1024);
        if (i % 64 == 0) std::fflush(stdout);
    }
}
