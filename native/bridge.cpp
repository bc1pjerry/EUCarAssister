// Minimal SCS 1.17 client. The host remains responsible for input mixing.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <cwchar>
#include <initializer_list>
#include "session.h"
#include "scssdk_input.h"
#include "scssdk_telemetry.h"
#include "eurotrucks2/scssdk_eut2.h"
#include "common/scssdk_telemetry_truck_common_channels.h"

namespace {
using namespace euca;
constexpr float turn = 6.28318530718f;
Session *shared = nullptr;
HANDLE handle = nullptr;
Guard control;
Feedback &status = control.state;
Request last{};
int cursor = 3;
bool sent = false;

bool connect() {
    if (shared) return true;
    control = {};
    last = {};
    status.pid = GetCurrentProcessId();
    status.protocol = abi;
    wchar_t name[96];
    swprintf_s(name, L"Local\\EUCarAssister.v3.%lu", status.pid);
    handle = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                0, sizeof(Session), name);
    if (!handle) return false;
    shared = static_cast<Session*>(MapViewOfFile(handle, FILE_MAP_WRITE|FILE_MAP_READ,
                                                0, 0, sizeof(Session)));
    if (!shared) {
        CloseHandle(handle);
        handle = nullptr;
        return false;
    }
    publish(shared, status);
    return true;
}

void disconnect(DWORD mask) {
    control.stop(Inactive);
    status.flags &= ~mask;
    publish(shared, status);
    if (!(status.flags & (Telemetry | Input)) && shared) {
        UnmapViewOfFile(shared);
        CloseHandle(handle);
        shared = nullptr;
        handle = nullptr;
    }
}

bool down(int k) { return (GetAsyncKeyState(k) & 0x8000) != 0; }

void update() {
    if (!shared) { control.stop(Inactive); return; }
    DWORD pid = 0;
    GetWindowThreadProcessId(GetForegroundWindow(), &pid);
    const bool foreground = pid == GetCurrentProcessId();
    const bool insert = down(VK_INSERT);
    if (!status.token && !insert) { control.previous_key = false; return; }
    Request r{};
    if (read_request(shared, r)) last = r;
    const bool manual = down('A') || down('D') || down('S') || down(VK_LEFT) || down(VK_RIGHT)
                     || down(VK_DOWN) || down(VK_SPACE) || down(VK_NUMPAD0);
    const bool cancel = down(VK_END) || down(VK_ESCAPE) || down(VK_PAUSE)
                     || down(VK_MENU) || down(VK_TAB) || down('1') || down('2') || down('3')
                     || down('4') || down('5') || down('6') || down('7') || down('8')
                     || down('9') || down('0') || down(VK_RBUTTON) || down(VK_MBUTTON);
    control.tick(now_us(), last, foreground, insert, cancel, manual, down('W') || down(VK_UP));
    publish(shared, status);
}

SCSAPI_VOID activity(scs_u8_t active, scs_context_t) {
    if (active) status.flags |= Active;
    else {
        status.flags &= ~Active;
        control.stop(Inactive);
    }
    publish(shared, status);
}

SCSAPI_RESULT next_event(scs_input_event_t *event, scs_u32_t flags, scs_context_t) {
    if (flags & SCS_INPUT_EVENT_CALLBACK_FLAG_first_in_frame) {
        update();
        const bool engaged = (status.flags & Driving) != 0;
        cursor = (engaged || sent || (flags & SCS_INPUT_EVENT_CALLBACK_FLAG_first_after_activation)) ? 0 : 3;
        sent = engaged;
    }
    if (cursor >= 3) return SCS_RESULT_not_found;
    event->input_index = cursor;
    event->value_float.value = status.output[cursor++];
    return SCS_RESULT_ok;
}

struct Channel { Field id; const char *name; scs_value_type_t type; scs_u32_t index = SCS_U32_NIL; };
#define TRUCK(id, name, kind) {id, SCS_TELEMETRY_TRUCK_CHANNEL_##name, SCS_VALUE_TYPE_##kind}
Channel channels[] = {
    TRUCK(Speed, speed, float), TRUCK(Limit, navigation_speed_limit, float),
    TRUCK(Distance, navigation_distance, float), TRUCK(Steer, input_steering, float),
    TRUCK(Throttle, input_throttle, float), TRUCK(Brake, input_brake, float),
    TRUCK(Effective, effective_steering, float),
    {WheelL, SCS_TELEMETRY_TRUCK_CHANNEL_wheel_steering, SCS_VALUE_TYPE_float, 0},
    {WheelR, SCS_TELEMETRY_TRUCK_CHANNEL_wheel_steering, SCS_VALUE_TYPE_float, 1},
    TRUCK(Yaw, local_angular_velocity, fvector), TRUCK(Head, head_offset, fplacement),
    TRUCK(Cruise, cruise_control, float), TRUCK(Gear, engine_gear, s32),
    TRUCK(Parking, parking_brake, bool), TRUCK(Engine, engine_enabled, bool),
    TRUCK(Left, lblinker, bool), TRUCK(Right, rblinker, bool)
};

SCSAPI_VOID sample(scs_string_t, scs_u32_t, const scs_value_t *v, scs_context_t context) {
    const auto &ch = *static_cast<Channel*>(context);
    const DWORD bit = 1u << ch.id;
    status.valid &= ~bit;
    if (!v || v->type != ch.type) return;
    float x;
    switch (ch.type) {
        case SCS_VALUE_TYPE_float: x = v->value_float.value; break;
        case SCS_VALUE_TYPE_s32: x = static_cast<float>(v->value_s32.value); break;
        case SCS_VALUE_TYPE_bool: x = v->value_bool.value ? 1.0f : 0.0f; break;
        case SCS_VALUE_TYPE_fvector: x = -turn * v->value_fvector.y; break;
        case SCS_VALUE_TYPE_fplacement: {
            auto a = v->value_fplacement.orientation;
            if (!std::isfinite(a.pitch)) return;
            status.fields[Pitch] = turn * std::remainder(a.pitch, 1.f);
            x = turn * std::remainder(a.heading, 1.f);
            break;
        }
        default: return;
    }
    if (ch.id == WheelL || ch.id == WheelR) x *= -turn;
    if (!std::isfinite(x)) return;
    status.fields[ch.id] = x;
    status.valid |= bit;
}

SCSAPI_VOID frame(scs_event_t ev, const void *, scs_context_t) {
    if (ev == SCS_TELEMETRY_EVENT_paused) {
        status.flags &= ~Running;
        control.stop(Paused);
    } else if (ev == SCS_TELEMETRY_EVENT_started) {
        status.flags |= Running;
        control.stop(Idle);
    } else if (ev == SCS_TELEMETRY_EVENT_frame_end) {
        status.sample_us = now_us();
    }
    publish(shared, status);
}
} // namespace

SCSAPI_RESULT scs_input_init(scs_u32_t version, const scs_input_init_params_t *base) {
    if (version != SCS_INPUT_VERSION_1_00 || !base) return SCS_RESULT_unsupported;
    auto p = static_cast<const scs_input_init_params_v100_t*>(base);
    if (std::strcmp(p->common.game_id, SCS_GAME_ID_EUT2)) return SCS_RESULT_unsupported;
    if (!connect()) return SCS_RESULT_generic_error;
    scs_input_device_input_t axes[] = {
        {"steering", "Steering", SCS_VALUE_TYPE_float, 0},
        {"aforward", "Throttle", SCS_VALUE_TYPE_float, 0},
        {"abackward", "Brake", SCS_VALUE_TYPE_float, 0},
    };
    scs_input_device_t device{};
    device.name = "eucarassister";
    device.display_name = "EUCarAssister";
    device.type = SCS_INPUT_DEVICE_TYPE_semantical;
    device.input_count = 3;
    device.inputs = axes;
    device.input_active_callback = activity;
    device.input_event_callback = next_event;
    cursor = 3;
    sent = false;
    if (p->register_device(&device) != SCS_RESULT_ok) {
        disconnect(Input|Active);
        return SCS_RESULT_generic_error;
    }
    status.flags |= Input | Active;
    publish(shared, status);
    p->common.log(SCS_LOG_TYPE_message, "EUCarAssister: input ready, disabled by default");
    return SCS_RESULT_ok;
}

SCSAPI_VOID scs_input_shutdown() { disconnect(Input|Active); }

SCSAPI_RESULT scs_telemetry_init(scs_u32_t version, const scs_telemetry_init_params_t *base) {
    if (version != SCS_TELEMETRY_VERSION_1_01 || !base) return SCS_RESULT_unsupported;
    auto p = static_cast<const scs_telemetry_init_params_v101_t*>(base);
    if (std::strcmp(p->common.game_id, SCS_GAME_ID_EUT2)) return SCS_RESULT_unsupported;
    if (!connect()) return SCS_RESULT_generic_error;
    status.valid = 0;
    status.sample_us = 0;
    for (auto ev: {SCS_TELEMETRY_EVENT_started, SCS_TELEMETRY_EVENT_paused, SCS_TELEMETRY_EVENT_frame_end}) {
        if (p->register_for_event(ev, frame, nullptr) != SCS_RESULT_ok) {
            disconnect(Telemetry|Running);
            return SCS_RESULT_generic_error;
        }
    }
    for (auto &ch: channels) {
        auto result = p->register_for_channel(ch.name, ch.index, ch.type,
             SCS_TELEMETRY_CHANNEL_FLAG_each_frame | SCS_TELEMETRY_CHANNEL_FLAG_no_value, sample, &ch);
        if (result != SCS_RESULT_ok) p->common.log(SCS_LOG_TYPE_warning, ch.name);
    }
    status.flags |= Telemetry;
    publish(shared, status);
    p->common.log(SCS_LOG_TYPE_message, "EUCarAssister: telemetry ready");
    return SCS_RESULT_ok;
}

SCSAPI_VOID scs_telemetry_shutdown() { disconnect(Telemetry|Running); }
