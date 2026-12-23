#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstring>
#include <cwchar>
#include <initializer_list>
#include "scssdk_telemetry.h"
#include "eurotrucks2/scssdk_eut2.h"
#include "common/scssdk_telemetry_truck_common_channels.h"

namespace {
struct Packet {
    volatile LONG seq;
    DWORD valid;
    ULONGLONG ms;
    float x, z, heading, speed, limit;
};
HANDLE mapping;
Packet *out;
Packet data{};
bool running;
struct Channel { const char *name; scs_value_type_t type; DWORD bit; float *field; };
Channel channels[] = {
    {SCS_TELEMETRY_TRUCK_CHANNEL_world_placement,SCS_VALUE_TYPE_dplacement,1,nullptr},
    {SCS_TELEMETRY_TRUCK_CHANNEL_speed,SCS_VALUE_TYPE_float,2,&data.speed},
    {SCS_TELEMETRY_TRUCK_CHANNEL_navigation_speed_limit,SCS_VALUE_TYPE_float,4,&data.limit}
};
SCSAPI_VOID sample(scs_string_t, scs_u32_t, const scs_value_t *v, scs_context_t ctx) {
    auto &ch = *static_cast<Channel*>(ctx);
    data.valid &= ~ch.bit;
    if (!v || v->type != ch.type) return;
    if (ch.field) *ch.field = v->value_float.value;
    else {
        auto &p = v->value_dplacement;
        data.x = static_cast<float>(p.position.x);
        data.z = static_cast<float>(p.position.z);
        data.heading = p.orientation.heading;
    }
    data.valid |= ch.bit;
}
SCSAPI_VOID event_cb(scs_event_t ev, const void*, scs_context_t) {
    if (ev != SCS_TELEMETRY_EVENT_frame_end) {
        running = ev == SCS_TELEMETRY_EVENT_started;
        data.valid = 0;
    }
    InterlockedIncrement(&out->seq);
    out->valid = running ? data.valid : 0;
    out->ms = GetTickCount64();
    out->x=data.x; out->z=data.z; out->heading=data.heading;
    out->speed=data.speed; out->limit=data.limit;
    InterlockedIncrement(&out->seq);
    data.valid = 0;
}
void release() {
    if (out) UnmapViewOfFile(out);
    if (mapping) CloseHandle(mapping);
    out=nullptr; mapping=nullptr; running=false; data.valid=0;
}
}
SCSAPI_RESULT scs_telemetry_init(scs_u32_t ver, const scs_telemetry_init_params_t *base) {
    if (!base || ver != SCS_TELEMETRY_VERSION_1_01) return SCS_RESULT_unsupported;
    auto p=static_cast<const scs_telemetry_init_params_v101_t*>(base);
    if (std::strcmp(p->common.game_id,SCS_GAME_ID_EUT2)) return SCS_RESULT_unsupported;
    wchar_t name[96];
    swprintf_s(name,L"Local\\EUCarAssister.Nav1.%lu",GetCurrentProcessId());
    mapping=CreateFileMappingW(INVALID_HANDLE_VALUE,nullptr,PAGE_READWRITE,0,sizeof(Packet),name);
    if (!mapping || GetLastError()==ERROR_ALREADY_EXISTS) { release(); return SCS_RESULT_generic_error; }
    out=static_cast<Packet*>(MapViewOfFile(mapping,FILE_MAP_WRITE,0,0,sizeof(Packet)));
    if (!out) { release(); return SCS_RESULT_generic_error; }
    for (auto ev : {SCS_TELEMETRY_EVENT_started,SCS_TELEMETRY_EVENT_paused,SCS_TELEMETRY_EVENT_frame_end})
        if (p->register_for_event(ev,event_cb,nullptr)!=SCS_RESULT_ok) {
            release(); return SCS_RESULT_generic_error;
        }
    for (auto &ch:channels)
        if (p->register_for_channel(ch.name,SCS_U32_NIL,ch.type,
            SCS_TELEMETRY_CHANNEL_FLAG_each_frame | SCS_TELEMETRY_CHANNEL_FLAG_no_value,sample,&ch)!=SCS_RESULT_ok && ch.bit==1) {
            release(); return SCS_RESULT_generic_error;
        }
    return SCS_RESULT_ok;
}
SCSAPI_VOID scs_telemetry_shutdown() { release(); }
