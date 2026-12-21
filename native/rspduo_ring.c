/*
 * rspduo_ring.dll - native stream callbacks for the SDRplay API (RSPduo Dual-Tuner).
 *
 * Why this exists
 * ---------------
 * In Dual-Tuner mode the API calls the stream callback with 252 samples per tuner,
 * ~7800 times per second per tuner (2 MS/s). A Python (ctypes) callback must take the
 * Python GIL on every call; while the DSP/GUI threads hold the GIL the API thread
 * waits and the API DROPS samples (measured: only 0.4-0.8 MS/s arrived).
 *
 * These C callbacks never touch Python. They copy the int16 I/Q samples into two
 * large lock-free ring buffers (single producer = API thread, single consumer =
 * Python worker) and log every packet (position, firstSampleNum, length, reset flag).
 * Python drains the rings in big chunks a few hundred times per second.
 *
 * Build (no Visual Studio needed):  python -m ziglang cc -O2 -shared -target x86_64-windows-gnu
 *                                   -o rspduo_ring.dll rspduo_ring.c        (see build.ps1)
 */
#include <stdint.h>
#include <string.h>

/* Linux / Raspberry Pi:  gcc -O2 -shared -fPIC -o rspduo_ring.so rspduo_ring.c  (build_linux.sh) */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

#define RING_SAMPLES (1u << 23)      /* per channel: 8 Mi samples = 4.2 s at 2 MS/s */
#define RING_MASK    (RING_SAMPLES - 1u)
#define REC_COUNT    (1u << 17)      /* packet records per channel: 131072 = 16 s of packets */
#define REC_MASK     (REC_COUNT - 1u)

/* Same layout as sdrplay_api_StreamCbParamsT */
typedef struct {
    unsigned int firstSampleNum;
    int grChanged;
    int rfChanged;
    int fsChanged;
    unsigned int numSamples;
} StreamCbParams;

typedef struct {
    uint64_t pos;            /* absolute sample position of the packet's first sample in the ring */
    uint32_t first;          /* API firstSampleNum */
    uint32_t n;              /* samples in packet */
    uint32_t reset;          /* reset flag from the API */
    uint32_t pad;
} PacketRec;                 /* 24 bytes */

static int16_t   g_i[2][RING_SAMPLES];
static int16_t   g_q[2][RING_SAMPLES];
static PacketRec g_rec[2][REC_COUNT];
static volatile uint64_t g_wpos[2];       /* total samples written per channel */
static volatile uint64_t g_rec_w[2];      /* total packet records written per channel */
static volatile uint64_t g_cb_count[2];

static void store(int ch, const short *xi, const short *xq, const StreamCbParams *p,
                  unsigned int n, unsigned int reset)
{
    uint64_t w = g_wpos[ch];
    uint32_t off = (uint32_t)(w & RING_MASK);
    uint32_t k = n;
    if (off + n > RING_SAMPLES) k = RING_SAMPLES - off;
    memcpy(&g_i[ch][off], xi, (size_t)k * 2);
    memcpy(&g_q[ch][off], xq, (size_t)k * 2);
    if (k < n) {
        memcpy(&g_i[ch][0], xi + k, (size_t)(n - k) * 2);
        memcpy(&g_q[ch][0], xq + k, (size_t)(n - k) * 2);
    }
    uint64_t r = g_rec_w[ch];
    PacketRec *rec = &g_rec[ch][r & REC_MASK];
    rec->pos = w;
    rec->first = p ? p->firstSampleNum : 0;
    rec->n = n;
    rec->reset = reset;
    /* publish: data first, then the counters (release ordering) */
    __atomic_store_n(&g_wpos[ch], w + n, __ATOMIC_RELEASE);
    __atomic_store_n(&g_rec_w[ch], r + 1, __ATOMIC_RELEASE);
    g_cb_count[ch]++;
}

EXPORT void streamA(short *xi, short *xq, StreamCbParams *p, unsigned int n, unsigned int reset, void *ctx)
{
    (void)ctx;
    store(0, xi, xq, p, n, reset);
}

EXPORT void streamB(short *xi, short *xq, StreamCbParams *p, unsigned int n, unsigned int reset, void *ctx)
{
    (void)ctx;
    store(1, xi, xq, p, n, reset);
}

/* ---- consumer side (called from Python) ---- */
EXPORT void ring_reset(void)
{
    g_wpos[0] = g_wpos[1] = 0;
    g_rec_w[0] = g_rec_w[1] = 0;
    g_cb_count[0] = g_cb_count[1] = 0;
}

EXPORT uint64_t ring_wpos(int ch)    { return __atomic_load_n(&g_wpos[ch], __ATOMIC_ACQUIRE); }
EXPORT uint64_t ring_rec_w(int ch)   { return __atomic_load_n(&g_rec_w[ch], __ATOMIC_ACQUIRE); }
EXPORT uint64_t ring_cb_count(int ch){ return g_cb_count[ch]; }
EXPORT int16_t *ring_i(int ch)       { return g_i[ch]; }
EXPORT int16_t *ring_q(int ch)       { return g_q[ch]; }
EXPORT PacketRec *ring_rec(int ch)   { return g_rec[ch]; }
EXPORT uint32_t ring_samples(void)   { return RING_SAMPLES; }
EXPORT uint32_t ring_rec_count(void) { return REC_COUNT; }
EXPORT uint32_t ring_rec_size(void)  { return (uint32_t)sizeof(PacketRec); }
