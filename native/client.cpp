#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include "session.h"

using namespace euca;

extern "C" __declspec(dllexport) int snapshot(Session *shared, Feedback *out) {
    if (!shared || !out) return 0;
    const auto *s = &shared->feedback;
    for (int n=0; n<4; n++) {
        // Observer processes open a FILE_MAP_READ view. Even a compare-exchange
        // with equal operands would require a writable page on Windows.
        const LONG start = ReadAcquire(&s->sequence);
        if (start & 1) continue;
        std::memcpy(out, s, sizeof(Feedback));
        MemoryBarrier();
        if (start == ReadAcquire(&s->sequence)) return 1;
    }
    return 0;
}

extern "C" __declspec(dllexport) int submit(Session *shared, const Request *r) {
    if (!shared || !r || (r->mode && !acceptable(*r))) return 0;
    auto *dest = &shared->request;
    // One writer per game. Repair a write interrupted by a previous process exit.
    const LONG odd = (InterlockedCompareExchange(&dest->sequence,0,0) + 1) | 1;
    InterlockedExchange(&dest->sequence, odd);
    std::memcpy(&dest->mode, &r->mode, sizeof(Request)-sizeof(LONG));
    InterlockedExchange(&dest->sequence, odd+1);
    return 1;
}
