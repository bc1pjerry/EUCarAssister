#pragma once
// Read-only GPS adapter for the Windows x64 ETS2 1.62.4.2 build.
// Only loaded by our existing ETS2 telemetry plugin. No engine calls, code
// patches, background walkers, or retained game object pointers.
#include <windows.h>
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace gps {
constexpr DWORD span = 192, stride = 64, history = 32;
constexpr DWORD max_nodes = 1u << 20; // sanity bound on the descriptor, not an allocation
enum class State : DWORD { unknown, unavailable, inactive, ok };
struct Window {
    ULONGLONG stamp;
    State state;
    DWORD total, offset, count, cursor, reserved;
    std::uint64_t nodes[span];
};
static_assert(sizeof(Window) == 1568 && offsetof(Window, nodes) == 32);

using Address = std::uintptr_t;
inline bool aligned(Address p) {
    return p >= 0x10000 && p < 0x0000800000000000ULL && !(p & 7);
}

// Read from this module's host only. Failed/partial copies invalidate the
// snapshot instead of dereferencing a pointer during a route swap.
inline bool copy(Address p, void *dst, size_t bytes) {
    SIZE_T n = 0;
    return aligned(p) && ReadProcessMemory(GetCurrentProcess(), reinterpret_cast<const void*>(p),
                                          dst, bytes, &n) && n == bytes;
}
template<class T> bool fetch(Address p, T &v) { return copy(p, &v, sizeof v); }

inline Address supported_image() {
    const auto base = reinterpret_cast<Address>(GetModuleHandleW(nullptr));
    if (!base || reinterpret_cast<Address>(GetModuleHandleW(L"eurotrucks2.exe")) != base) return 0;
    IMAGE_DOS_HEADER dos{};
    IMAGE_NT_HEADERS64 nt{};
    if (!fetch(base, dos) || dos.e_magic != IMAGE_DOS_SIGNATURE || dos.e_lfanew != 360 ||
        !fetch(base + dos.e_lfanew, nt) || nt.Signature != IMAGE_NT_SIGNATURE ||
        nt.FileHeader.Machine != IMAGE_FILE_MACHINE_AMD64 ||
        nt.FileHeader.TimeDateStamp != 0x6b1fc7b1 || nt.OptionalHeader.SizeOfImage != 0x39f9000 ||
        nt.OptionalHeader.CheckSum != 0x334e9ca) return 0;
    return base;
}

// ABI facts for this build. The global slot and embedded GPS location were
// checked against the installed executable. See README for compatibility.
constexpr Address session_slot = 0x3717168, gps_member = 0x4128;
struct List {
    Address table, items;
    std::uint64_t count, capacity;
    bool operator==(const List&) const = default;
};
struct Anchor {
    Address session, task;
    List list;
    bool operator==(const Anchor&) const = default;
};
struct Step {
    Address ref;
    unsigned char unused[12];
    float remaining;
    unsigned char tail[8];
};
static_assert(sizeof(Step) == 32 && offsetof(Step, remaining) == 20 && sizeof(List) == 32);

inline bool in_tables(Address base, Address p) {
    return aligned(p) && p >= base + 0x1df4000 && p < base + 0x273d000;
}

inline bool anchor(Address base, Anchor &a) {
    Address table = 0;
    if (!fetch(base + session_slot, a.session) || !fetch(a.session, table) || !in_tables(base, table))
        return false;
    const auto gps = a.session + gps_member;
    if (!fetch(gps, table) || !in_tables(base, table) || !fetch(gps + 0x28, a.task)) return false;
    if (!a.task) return true;
    if (!aligned(a.task) || !fetch(a.task + 0x50, a.list) || !in_tables(base, a.list.table)) return false;
    return a.list.count <= max_nodes && a.list.count <= a.list.capacity &&
           (!a.list.count || aligned(a.list.items));
}

inline bool valid_distance(float d) { return std::isfinite(d) && d >= 0 && d <= 100000000; }

// Locate the vehicle by distance to destination. Read O(log n) samples and
// one bounded, overlapping block, including when the game keeps passed nodes.
inline bool read_window(Address base, float distance, Window &w) {
    Anchor a{};
    if (!valid_distance(distance) || !anchor(base, a)) return false;
    if (!a.task || !a.list.count) {
        w.state = State::inactive;
        return true;
    }
    const auto n = static_cast<DWORD>(a.list.count);
    const auto item = [&](DWORD i) { return a.list.items + sizeof(Step) * i; };
    Step first{}, last{};
    if (!fetch(item(0), first) || !fetch(item(n - 1), last) ||
        !valid_distance(first.remaining) || !valid_distance(last.remaining)) return false;
    const bool reversed = first.remaining < last.remaining;
    DWORD begin = 0, end = n;
    while (begin < end) {
        const DWORD mid = begin + (end - begin) / 2;
        Step probe{};
        if (!fetch(item(reversed ? n - 1 - mid : mid), probe) ||
            !valid_distance(probe.remaining)) return false;
        if (probe.remaining > distance) begin = mid + 1;
        else end = mid;
    }
    w.total = n;
    w.offset = begin > history ? (begin - history) / stride * stride : 0;
    w.cursor = begin - w.offset;
    w.count = std::min(span, n - w.offset);
    const DWORD raw = reversed ? n - w.offset - w.count : w.offset;
    Step part[span], check[span];
    const size_t bytes = sizeof(Step) * w.count;
    if (!copy(item(raw), part, bytes)) return false;
    float prev = 100000000;
    for (DWORD i = 0; i < w.count; ++i) {
        const auto &s = part[reversed ? w.count - 1 - i : i];
        if (!valid_distance(s.remaining) || s.remaining > prev ||
            (i < w.cursor) != (s.remaining > distance)) return false;
        prev = s.remaining;
        // Missing nodes are breaks. Do not join the two sides on the phone.
        if (s.ref && (!aligned(s.ref) || !fetch(s.ref + 0x30, w.nodes[i]))) return false;
    }
    Anchor after{};
    if (!copy(item(raw), check, bytes) || !anchor(base, after) || !(after == a)) return false;
    for (DWORD i = 0; i < w.count; ++i)
        if (check[i].ref != part[i].ref || check[i].remaining != part[i].remaining) return false;
    w.state = State::ok;
    return true;
}

class Reader {
    Address base = 0;
    HANDLE request = nullptr;
    ULONGLONG requested = 0;
    Window cached{};
public:
    void init() {
        base = supported_image();
        if (!base) return;
        wchar_t name[96];
        swprintf_s(name, L"Local\\EUCarAssister.GpsRequest.%lu", GetCurrentProcessId());
        request = CreateEventW(nullptr, FALSE, FALSE, name);
        if (request && GetLastError() == ERROR_ALREADY_EXISTS) close();
    }
    void close() {
        if (request) CloseHandle(request);
        request = nullptr;
        requested = 0;
        cached = {};
    }
    const Window &sample(ULONGLONG now, bool active, float distance) {
        if (!active || !valid_distance(distance)) {
            cached = {};
            requested = 0;
        } else if (!distance || !request) {
            cached = {};
            cached.state = distance ? State::unavailable : State::inactive;
            cached.stamp = now;
        } else {
            // The authenticated phone service signals demand, never a pointer,
            // node index or other game input. Stop reading when it disconnects.
            if (WaitForSingleObject(request, 0) == WAIT_OBJECT_0) requested = now;
            if (!requested || now - requested > 800) cached = {};
            else if (!cached.stamp || now - cached.stamp >= 150) {
                Window update{};
                if (!read_window(base, distance, update)) update = {};
                update.stamp = now;
                cached = update;
            }
        }
        return cached;
    }
};
}
