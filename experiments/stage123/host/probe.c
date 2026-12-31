// The same firmware client is built as C11 and C++17.
#include <inttypes.h>
#include <stdio.h>
#include "panel.h"

static void readout(uint32_t *base) {
    uint32_t gain = panel_read_gain(base);
    uint32_t version = panel_read_version(base);
    uint32_t pending = panel_read_pending(base);
    uint32_t errors = panel_take_errors(base);
    printf("%" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n",
           gain, version, pending, errors);
}

static void show_window(const uint32_t *words) {
    for (unsigned i = 0; i < 5; ++i) printf("%" PRIu32 " ", words[i]);
    puts("");
}

int main(void) {
    uint32_t window[5];
    const uint32_t metadata[] = {
        PANEL_GAIN_OFFSET, PANEL_VERSION_OFFSET, PANEL_PENDING_OFFSET, PANEL_ERRORS_OFFSET,
        PANEL_GAIN_MASK, PANEL_VERSION_MASK, PANEL_PENDING_MASK, PANEL_ERRORS_MASK,
        PANEL_GAIN_RESET, PANEL_PENDING_RESET, PANEL_ERRORS_RESET
    };
    for (size_t i = 0; i < sizeof metadata / sizeof metadata[0]; ++i)
        printf("%" PRIu32 " ", metadata[i]);
    puts("");

    // Tag each word with its byte address; high bits test the read masks.
    for (unsigned i = 0; i < 5; ++i) window[i] = 0xffffff00u | (4 * i);
    readout(window);
    panel_write_gain(window, 0xffffe7a5u);
    show_window(window);
    panel_clear_pending(window, 0xa5a50c33u);
    show_window(window);

    // Only the Xumi design applies W1C and read-clear side effects.
    while (scanf("%" SCNu32, &window[0]) == 1) {
        for (unsigned i = 1; i < 5; ++i)
            if (scanf("%" SCNu32, &window[i]) != 1) return 1;
        readout(window);
    }
}
