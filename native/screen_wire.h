#pragma once

// Private pixel transport for the cab display. No addresses, input events or
// paths are exchanged. All timestamps are QPC microseconds on the same host.
#include <windows.h>
#include <cstdint>
#include <cstddef>
#include <cstring>

namespace cab {
constexpr DWORD protocol = 0x45534701;
constexpr unsigned width = 768, height = 432;
constexpr unsigned thumb_w = 192, thumb_h = 108, slots = 48;
constexpr uint64_t max_age = 300000;

struct Stats {
    DWORD version, pid, running, ready;
    DWORD ticks, calls, views, samples;
    DWORD errors, uploaded, substitutions, last_target;
    DWORD last_sequence, deferred, candidates, busy;
    uint64_t last_draw;
    DWORD held, interrupted;       // previous frame reused, upload raced writer
    DWORD reserved[12];
};

struct Command {
    LONG sequence;
    DWORD mode;                     // 0 release, 1 discover, 2 display
    DWORD targets[4];               // per-resource, per-session identities
    DWORD preferred, reserved;
    uint64_t heartbeat, captured;
    DWORD padding[4];
};

struct Tile {
    LONG sequence;
    DWORD id, w, h, format, bind, levels, samples;
    uint64_t captured, seen;
    DWORD uses, padding[3];
    BYTE rgba[thumb_h][thumb_w][4];
};

struct Display {
    Stats stats;
    Command command;
    BYTE pixels[height][width][4];   // opaque RGBA, tightly packed
    Tile tiles[slots];
};

static_assert(sizeof(Stats) == 128 && sizeof(Command) == 64);
static_assert(offsetof(Tile, rgba) == 64 && offsetof(Display, pixels) == 192);

inline uint64_t now() noexcept {
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return t.QuadPart / f.QuadPart * 1000000ull +
           t.QuadPart % f.QuadPart * 1000000ull / f.QuadPart;
}

inline bool fresh(uint64_t time, uint64_t stamp, uint64_t limit) {
    return stamp && time >= stamp && time - stamp <= limit;
}

inline bool read(const Display *display, Command &copy) {
    auto *s = reinterpret_cast<const volatile LONG*>(&display->command.sequence);
    LONG before = *s;
    if (!before || before & 1) return false;
    MemoryBarrier();
    std::memcpy(&copy, &display->command, sizeof(copy));
    MemoryBarrier();
    return before == *s && copy.sequence == before;
}

inline bool active(const Command &cmd, uint64_t time) {
    return (cmd.mode == 1 || cmd.mode == 2) && fresh(time, cmd.heartbeat, max_age);
}

inline bool selected(const Command &cmd, DWORD id, uint64_t time) {
    if (!id || cmd.mode != 2 || !active(cmd, time) || !fresh(time, cmd.captured, max_age))
        return false;
    for (DWORD candidate: cmd.targets) if (candidate == id) return true;
    return false;
}
} // namespace cab
