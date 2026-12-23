#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstring>
#include <cwchar>
#include <initializer_list>
#include "scssdk_telemetry.h"
#include "eurotrucks2/scssdk_eut2.h"
#include "common/scssdk_telemetry_common_configs.h"
#include "common/scssdk_telemetry_truck_common_channels.h"
#include "gps.h"

namespace {
// Nav2 wire layout, shared with euca/nav.py. No SDK pointers survive a callback.
struct Depot {
    char city_id[64], company_id[64], city[192], company[192];
};
enum class JobState : DWORD { unknown, no_job, load_unknown, not_loaded, loaded };
struct Job {
    JobState state;
    Depot destination, source;
};
struct Packet {
    volatile LONG seq;
    DWORD valid;
    ULONGLONG ms;
    float x, z, heading, speed, limit, distance, seconds;
    Job job;
};
static_assert(sizeof(Packet) == 1072);
struct Nav3 {
    Packet fix;
    gps::Window route;
};
static_assert(offsetof(Nav3, route) == 1072 && sizeof(Nav3) == 2640);
gps::Reader reader;
HANDLE mapping;
Nav3 *shared;
Packet data{};
bool running;
struct Channel { const char *name; scs_value_type_t type; DWORD bit; float *field; };
Channel channels[] = {
    {SCS_TELEMETRY_TRUCK_CHANNEL_world_placement,SCS_VALUE_TYPE_dplacement,1,nullptr},
    {SCS_TELEMETRY_TRUCK_CHANNEL_speed,SCS_VALUE_TYPE_float,2,&data.speed},
    {SCS_TELEMETRY_TRUCK_CHANNEL_navigation_speed_limit,SCS_VALUE_TYPE_float,4,&data.limit},
    {SCS_TELEMETRY_TRUCK_CHANNEL_navigation_distance,SCS_VALUE_TYPE_float,8,&data.distance},
    {SCS_TELEMETRY_TRUCK_CHANNEL_navigation_time,SCS_VALUE_TYPE_float,16,&data.seconds}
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
template<size_t N>
void text(char (&field)[N], const scs_value_t &value) {
    std::memset(field, 0, N);
    if (value.type != SCS_VALUE_TYPE_string || !value.value_string.value) return;
    const char *s = value.value_string.value;
    const size_t count = strnlen_s(s, N);
    if (count < N) std::memcpy(field, s, count); // Never truncate a UTF-8 name or ID.
}
Job read_job(const scs_named_value_t *attributes) {
    Job job{};
    if (!attributes) return job;
    // A job notification replaces the entire configuration, including missing attributes.
    job.state = attributes->name ? JobState::load_unknown : JobState::no_job;
    for (size_t i = 0; i < 128; ++i) {
        const auto name = attributes[i].name;
        if (!name) return job;
        const auto &value = attributes[i].value;
        if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_destination_city_id)) text(job.destination.city_id, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_destination_company_id)) text(job.destination.company_id, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_destination_city)) text(job.destination.city, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_destination_company)) text(job.destination.company, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_source_city_id)) text(job.source.city_id, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_source_company_id)) text(job.source.company_id, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_source_city)) text(job.source.city, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_source_company)) text(job.source.company, value);
        else if (!std::strcmp(name, SCS_TELEMETRY_CONFIG_ATTRIBUTE_is_cargo_loaded) && value.type == SCS_VALUE_TYPE_bool)
            job.state = value.value_bool.value ? JobState::loaded : JobState::not_loaded;
    }
    return {}; // Missing terminator.
}
void publish() {
    Packet *out = &shared->fix;
    const auto now = GetTickCount64();
    const auto &route = reader.sample(now, running && (data.valid & 9) == 9, data.distance);
    InterlockedIncrement(&out->seq);
    out->valid = running ? data.valid : 0;
    out->ms = now;
    out->x=data.x; out->z=data.z; out->heading=data.heading;
    out->speed=data.speed; out->limit=data.limit;
    out->distance=data.distance; out->seconds=data.seconds; out->job=data.job;
    shared->route = route;
    InterlockedIncrement(&out->seq);
    // Dynamic channels have to arrive again next frame. The SDK only sends job
    // configuration at initialization and on changes, including while paused.
    data.valid = 0;
}
SCSAPI_VOID event_cb(scs_event_t ev, const void *info, scs_context_t) {
    if (ev == SCS_TELEMETRY_EVENT_configuration) {
        auto config = static_cast<const scs_telemetry_configuration_t*>(info);
        if (config && config->id && std::strcmp(config->id, SCS_TELEMETRY_CONFIG_job)) return;
        data.job = config && config->id ? read_job(config->attributes) : Job{};
        data.valid = 0;
    } else if (ev != SCS_TELEMETRY_EVENT_frame_end) {
        running = ev == SCS_TELEMETRY_EVENT_started;
        data.valid = 0;
    }
    publish();
}
void release() {
    running=false; data.valid=0; data.job={};
    if (shared) { publish(); UnmapViewOfFile(shared); }
    reader.close();
    if (mapping) CloseHandle(mapping);
    shared=nullptr; mapping=nullptr;
}
}
SCSAPI_RESULT scs_telemetry_init(scs_u32_t ver, const scs_telemetry_init_params_t *base) {
    if (!base || ver != SCS_TELEMETRY_VERSION_1_01) return SCS_RESULT_unsupported;
    auto p=static_cast<const scs_telemetry_init_params_v101_t*>(base);
    if (!p->common.game_id || std::strcmp(p->common.game_id,SCS_GAME_ID_EUT2) ||
        !p->register_for_event || !p->register_for_channel) return SCS_RESULT_unsupported;
    wchar_t name[96];
    swprintf_s(name,L"Local\\EUCarAssister.Nav3.%lu",GetCurrentProcessId());
    mapping=CreateFileMappingW(INVALID_HANDLE_VALUE,nullptr,PAGE_READWRITE,0,sizeof(Nav3),name);
    if (!mapping || GetLastError()==ERROR_ALREADY_EXISTS) { release(); return SCS_RESULT_generic_error; }
    shared=static_cast<Nav3*>(MapViewOfFile(mapping,FILE_MAP_WRITE,0,0,sizeof(Nav3)));
    if (!shared) { release(); return SCS_RESULT_generic_error; }
    reader.init();
    for (auto ev : {SCS_TELEMETRY_EVENT_started,SCS_TELEMETRY_EVENT_paused,SCS_TELEMETRY_EVENT_frame_end})
        if (p->register_for_event(ev,event_cb,nullptr)!=SCS_RESULT_ok) {
            release(); return SCS_RESULT_generic_error;
        }
    // Missing optional data must not stop the position service.
    p->register_for_event(SCS_TELEMETRY_EVENT_configuration,event_cb,nullptr);
    for (auto &ch:channels)
        if (p->register_for_channel(ch.name,SCS_U32_NIL,ch.type,
            SCS_TELEMETRY_CHANNEL_FLAG_each_frame | SCS_TELEMETRY_CHANNEL_FLAG_no_value,sample,&ch)!=SCS_RESULT_ok && ch.bit==1) {
            release(); return SCS_RESULT_generic_error;
        }
    return SCS_RESULT_ok;
}
SCSAPI_VOID scs_telemetry_shutdown() { release(); }
