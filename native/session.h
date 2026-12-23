#pragma once

#include <windows.h>
#include <cstdint>
#include <cmath>
#include <cstring>

// ETS2 invokes both SDKs on the game thread. Each half of the mapping has
// exactly one writer. Never hold a lock, wait for Python, or allocate per tick.
namespace euca {
constexpr DWORD abi = 0x45554303;
enum Field { Speed, Limit, Distance, Steer, Throttle, Brake, Effective, WheelL, WheelR,
             Yaw, Head, Cruise, Gear, Parking, Engine, Left, Right, Pitch, FieldCount };
constexpr DWORD required = (1u<<Speed)|(1u<<Steer)|(1u<<Throttle)|(1u<<Brake)|
    (1u<<Effective)|(1u<<WheelL)|(1u<<WheelR)|(1u<<Yaw)|(1u<<Head)|
    (1u<<Parking)|(1u<<Engine)|(1u<<Gear)|(1u<<Cruise);

enum Status : DWORD { Telemetry = 1, Input = 2, Running = 4, Active = 8, Driving = 16 };
enum Stop : DWORD { Idle, Stopped, Background, Paused, Override, Timeout, Invalid, Inactive, NoData, View };

struct Feedback {
    LONG sequence;
    DWORD protocol, pid, flags;
    uint64_t sample_us, token;
    DWORD reason, valid;
    float fields[FieldCount];
    float output[3];
    DWORD reserved;
};
struct Request {
    LONG sequence;
    DWORD mode;  // 0 release, 1 steering, 2 steering + pedals
    uint64_t token, image_us;
    float steer, throttle, brake;
    DWORD reserved;
};
struct Session {
    Feedback feedback;
    Request request;
};
static_assert(sizeof(Feedback)==128 && sizeof(Request)==40 && sizeof(Session)==168);

inline uint64_t now_us() noexcept {
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return t.QuadPart / f.QuadPart * 1000000ull +
           t.QuadPart % f.QuadPart * 1000000ull / f.QuadPart;
}

inline bool current(uint64_t now, uint64_t sample, uint64_t max_age) {
    return sample != 0 && sample <= now && now-sample <= max_age;
}

inline bool read_request(Session *session, Request &request) {
    auto *s = &session->request;
    const LONG before = InterlockedCompareExchange(&s->sequence, 0, 0);
    if (before & 1) return false;
    std::memcpy(&request, s, sizeof(request));
    return before == InterlockedCompareExchange(&s->sequence, 0, 0);
}

inline void publish(Session *session, const Feedback &feedback) {
    if (!session) return;
    auto *s = &session->feedback;
    InterlockedIncrement(&s->sequence);
    std::memcpy(&s->protocol, &feedback.protocol, sizeof(Feedback)-sizeof(LONG));
    InterlockedIncrement(&s->sequence);
}

inline bool acceptable(const Request &r) {
    return (r.mode == 1 || r.mode == 2) && std::isfinite(r.steer)
        && std::isfinite(r.throttle) && std::isfinite(r.brake)
        && std::abs(r.steer) <= 0.55f && r.throttle >= 0 && r.throttle <= 0.85f
        && r.brake >= 0 && r.brake <= 1 && !(r.throttle && r.brake)
        && (r.mode == 2 || (!r.throttle && !r.brake));
}

struct Guard {
    Feedback state{};
    DWORD mode = 0;
    float head_at_start = 0, pitch_at_start = 0;
    bool previous_key = false;

    void stop(Stop why) {
        state.flags &= ~Driving;
        state.token = mode = 0;
        state.reason = why;
        for (auto &v: state.output) v = 0;
    }

    // The physical Insert key is observed here, never synthesized by the app.
    // A new key edge is required after any loss of authority, including a stall.
    void tick(uint64_t now, const Request &request, bool foreground,
              bool insert, bool cancel, bool manual, bool pedals) {
        const bool start = insert && !previous_key;
        previous_key = insert;
        if (!start && !state.token) return;
        if (cancel || (start && state.token)) return stop(Stopped);
        if (!foreground) return stop(Background);
        if (!(state.flags & Running)) return stop(Paused);
        if ((state.flags & (Input|Active|Telemetry)) != (Input|Active|Telemetry)) return stop(Inactive);
        if (!current(now, state.sample_us, 120000) || (state.valid & required) != required)
            return stop(NoData);
        const float *v = state.fields;
        if (v[Gear] < 1 || v[Parking] || !v[Engine] || v[Speed] < 3.0f || v[Speed] > 35.0f)
            return stop(Invalid);
        if (manual || std::abs(v[Steer]+state.output[0]) > 0.085f ||
            v[Brake] > state.output[2]+0.04f ||
            (mode == 2 && (pedals || v[Throttle] > state.output[1]+0.06f || v[Cruise] > 0.1f)))
            return stop(Override);
        if (start) {
            state.token = now;
            state.reason = Idle;
            head_at_start = v[Head];
            pitch_at_start = v[Pitch];
        }
        if (std::abs(head_at_start - v[Head]) > 0.055f ||
            std::abs(pitch_at_start - v[Pitch]) > 0.04f) return stop(View);
        if (request.token != state.token || !request.mode) {
            if (mode || request.token == state.token || now-state.token > 350000) stop(Timeout);
            return;
        }
        if (!mode && now-state.token > 350000) return stop(Timeout);
        if (mode && mode != request.mode) return stop(Invalid);
        if (!current(now, request.image_us, 150000)) return stop(Timeout);
        if (!acceptable(request)) return stop(Invalid);
        if (request.mode == 2 && (pedals || v[Cruise] > .1f ||
                                  v[Throttle] > state.output[1]+.06f)) return stop(Override);
        mode = request.mode;
        state.flags |= Driving;
        state.output[0] = request.steer;
        state.output[1] = request.throttle;
        state.output[2] = request.brake;
    }
};
} // namespace euca
