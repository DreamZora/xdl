// Rotate by five bits, then add the signed sample modulo 2^32.
// The volatile source forces real byte loads, even at -O2.
static const volatile signed char samples[] = {-128, 127, 0, -1, 1, 42};

__attribute__((noinline))
static unsigned update(unsigned state, int sample) {
    return ((state << 5) | (state >> 27)) + (unsigned)sample;
}

unsigned kernel(void) {
    unsigned state = 0x13579bdfu;
    for (unsigned i = 0; i < sizeof samples; ++i)
        state = update(state, samples[i]);
    return state;
}
