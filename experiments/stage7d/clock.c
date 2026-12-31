// Four timestamps per process, never a foreign call per vector.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#ifdef __cplusplus
extern "C"
#endif
void xumi_mark(void) {
    struct timespec t;
    static int count;
    static int64_t stamp[4];
    if (count >= 4 || clock_gettime(CLOCK_MONOTONIC, &t) != 0)
        abort();
    stamp[count++] = (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
    if (count == 4)
        fprintf(stderr, "segments %lld %lld %lld\n",
                (long long)(stamp[1] - stamp[0]), (long long)(stamp[2] - stamp[1]),
                (long long)(stamp[3] - stamp[2]));
}

#ifdef XUMI_VPI
#include <vpi_user.h>
static PLI_INT32 mark(PLI_BYTE8 *unused) {
    (void)unused;
    xumi_mark();
    return 0;
}

static void install(void) {
    s_vpi_systf_data info = {0};
    info.type = vpiSysTask;
    info.tfname = "$xumi_mark";
    info.calltf = mark;
    vpi_register_systf(&info);
}
void (*vlog_startup_routines[])(void) = { install, NULL };
#endif
