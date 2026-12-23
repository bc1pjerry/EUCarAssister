// EUCarAssister cab display. SCS loads this optional DLL as a telemetry client.
// Only substitute the shader view at draw time. Never overwrite a game texture,
// patch an engine instruction, locate an internal object or install an input device.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define D3D11_NO_HELPERS
#define CINTERFACE
#define COBJMACROS
#include "screen_wire.h"
#include <d3d11.h>
#include <DirectXPackedVector.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cwchar>
#include <utility>
#include "MinHook.h"
#include "scssdk_telemetry.h"
#include "eurotrucks2/scssdk_eut2.h"

namespace {
using namespace cab;
using Context = ID3D11DeviceContext;
using View = ID3D11ShaderResourceView;
using Texture = ID3D11Texture2D;
using Device = ID3D11Device;
using Bind = decltype(ID3D11DeviceContextVtbl::PSSetShaderResources);

template<class T> void release(T *&ptr) {
    if (ptr) { ptr->lpVtbl->Release(ptr); ptr = nullptr; }
}

HANDLE mapping{};
Display *shared{};
std::atomic<bool> enabled{false};
std::atomic<uint64_t> frameTime{};
std::atomic<unsigned> users{};
Bind original{};
void *binding{};
SRWLOCK access = SRWLOCK_INIT;
bool driving{};
uint64_t lastHeartbeat{};

// D3D private data goes away with the resource, unlike a raw pointer cache.
// No reference to a game view, back buffer or context is retained across calls.
constexpr GUID identity{0x7e307236,0x2539,0x44e4,{0x83,0xe2,0x2c,0x76,0x53,0x21,0x2d,0xb3}};
struct Name { uint64_t cookie; DWORD id, index; };
struct Candidate {
    DWORD id{};
    uint64_t last{}, copied{}, received{};
    DXGI_FORMAT format{};
};
struct Readback {
    Texture *copy{};
    DWORD index{}, id{}, w{}, h{};
    DXGI_FORMAT format{};
    uint64_t when{};
};
// Never map the surface that is currently visible. The back surface can be
// discarded if the publisher changes sequence during a row copy.
struct Surface {
    View *view{};
    Texture *pixels{};
    DXGI_FORMAT format{};

    void clear() {
        release(view);
        release(pixels);
    }

    bool prepare(Device *device, DXGI_FORMAT desired) {
        if (view && format == desired) return true;
        clear();
        format = desired;
        D3D11_TEXTURE2D_DESC desc{};
        desc.Width = width; desc.Height = height;
        desc.ArraySize = desc.MipLevels = desc.SampleDesc.Count = 1;
        desc.Usage = D3D11_USAGE_DYNAMIC;
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        desc.Format = format;
        if (FAILED(ID3D11Device_CreateTexture2D(device, &desc, nullptr, &pixels))) return false;
        if (FAILED(ID3D11Device_CreateShaderResourceView(device,
                reinterpret_cast<ID3D11Resource*>(pixels), nullptr, &view))) return false;
        return true;
    }
};

struct Graphics {
    Device *device{};
    Context *immediate{}; // comparison only; no lifetime extension
    Surface front{}, back{};
    Command displayed{};
    DWORD nextId{};
    uint64_t epoch{}, lastCopy{}, cookie{};
    Readback pending{};
    std::array<Candidate, slots> candidates{};

    void clear() {
        release(pending.copy);
        pending = {};
        front.clear();
        back.clear();
        release(device);
        immediate = nullptr;
        displayed = {};
        for (auto &candidate: candidates) candidate = {};
    }

    // A loose, inexpensive eligibility test, never a reason to substitute.
    // A live view is selected by EUCarAssister from its visual GPS features.
    static bool eligible(const D3D11_TEXTURE2D_DESC &d, DXGI_FORMAT f) {
        if (d.ArraySize != 1 || d.SampleDesc.Count != 1 ||
            d.Width < 128 || d.Height < 64 || d.Width > 4096 || d.Height > 4096 ||
            d.Width * d.Height > 4194304 || d.Width * 2 < d.Height || d.Width > d.Height * 5)
            return false;
        if (!(d.BindFlags & D3D11_BIND_SHADER_RESOURCE) || d.Usage == D3D11_USAGE_IMMUTABLE)
            return false;
        const bool power = !(d.Width & (d.Width - 1)) && !(d.Height & (d.Height - 1));
        if (!(d.BindFlags & D3D11_BIND_RENDER_TARGET) && (!power || d.MipLevels > 1))
            return false;
        switch (f) {
        case DXGI_FORMAT_R8G8B8A8_UNORM:
        case DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:
        case DXGI_FORMAT_B8G8R8A8_UNORM:
        case DXGI_FORMAT_B8G8R8A8_UNORM_SRGB:
        case DXGI_FORMAT_B8G8R8X8_UNORM:
        case DXGI_FORMAT_B8G8R8X8_UNORM_SRGB:
        case DXGI_FORMAT_R10G10B10A2_UNORM:
        case DXGI_FORMAT_R16G16B16A16_FLOAT: return true;
        default: return false;
        }
    }

    int assign(View *view, uint64_t time) {
        D3D11_SHADER_RESOURCE_VIEW_DESC desc{};
        ID3D11ShaderResourceView_GetDesc(view, &desc);
        if (desc.ViewDimension != D3D11_SRV_DIMENSION_TEXTURE2D || desc.Texture2D.MostDetailedMip)
            return -1;
        ID3D11Resource *resource{};
        ID3D11ShaderResourceView_GetResource(view, &resource);
        if (!resource) return -1;
        D3D11_TEXTURE2D_DESC tex{};
        auto texture = reinterpret_cast<Texture*>(resource);
        ID3D11Texture2D_GetDesc(texture, &tex);
        release(resource);
        if (!eligible(tex, desc.Format)) return -1;
        unsigned n = 0;
        for (; n < slots; ++n)
            if (!candidates[n].id || time > candidates[n].last + 1800000) break;
        if (n == slots) return -2;
        const DWORD id = ++nextId;
        Name tag{cookie, id, n};
        if (FAILED(ID3D11ShaderResourceView_SetPrivateData(view, identity, sizeof(tag), &tag))) return -1;
        candidates[n] = {id, time, 0, 0, desc.Format};
        auto &tile = shared->tiles[n];
        InterlockedIncrement(&tile.sequence);
        tile.id = id; tile.w = tex.Width; tile.h = tex.Height;
        tile.format = desc.Format; tile.bind = tex.BindFlags; tile.levels = tex.MipLevels;
        tile.samples = 0; tile.captured = 0; tile.seen = time; tile.uses = 0;
        InterlockedIncrement(&tile.sequence);
        ++shared->stats.candidates;
        return static_cast<int>(n);
    }

    int identify(View *view, uint64_t time) {
        Name key{};
        UINT size = sizeof(key);
        if (SUCCEEDED(ID3D11ShaderResourceView_GetPrivateData(view, identity, &size, &key))
            && size == sizeof(key) && cookie == key.cookie) {
            if (!key.id) return -1;
            if (key.index < slots && candidates[key.index].id == key.id)
                return static_cast<int>(key.index);
        }
        ++shared->stats.views;
        int found = assign(view, time);
        if (found == -1) {
            const Name skip{cookie, 0, 0};
            ID3D11ShaderResourceView_SetPrivateData(view, identity, sizeof(skip), &skip);
        }
        return found;
    }

    // One delayed readback at most. Never wait for the GPU, and never read
    // arbitrary desktop windows. Only a small downsample goes to the local app.
    void sample(Context *ctx, View *view, unsigned n, uint64_t time) {
        ID3D11Resource *source{};
        ID3D11ShaderResourceView_GetResource(view, &source);
        if (!source) return;
        D3D11_TEXTURE2D_DESC desc{};
        ID3D11Texture2D_GetDesc(reinterpret_cast<Texture*>(source), &desc);
        desc.MipLevels = 1;
        desc.BindFlags = 0;
        desc.MiscFlags = 0;
        desc.Usage = D3D11_USAGE_STAGING;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        lastCopy = time;
        candidates[n].copied = time;
        Texture *staging{};
        if (SUCCEEDED(ID3D11Device_CreateTexture2D(device, &desc, nullptr, &staging))) {
            ID3D11DeviceContext_CopySubresourceRegion(ctx, reinterpret_cast<ID3D11Resource*>(staging),
                                                    0, 0, 0, 0, source, 0, nullptr);
            pending = {staging, n, candidates[n].id, desc.Width, desc.Height,
                       candidates[n].format, time};
        } else ++shared->stats.errors;
        release(source);
    }

    static void pixel(const BYTE *row, unsigned x, DXGI_FORMAT f, BYTE *dst) {
        dst[3] = 255;
        if (f == DXGI_FORMAT_R16G16B16A16_FLOAT) {
            const auto *rgb = reinterpret_cast<const uint16_t*>(row) + x * 4;
            for (int i = 0; i < 3; ++i) {
                float val = DirectX::PackedVector::XMConvertHalfToFloat(rgb[i]);
                dst[i] = static_cast<BYTE>(std::min(1.f, std::max(0.f, val)) * 255.f);
            }
        } else if (f == DXGI_FORMAT_R10G10B10A2_UNORM) {
            DWORD rgba = reinterpret_cast<const DWORD*>(row)[x];
            for (int i = 0; i < 3; ++i) dst[i] = static_cast<BYTE>(rgba >> (2 + 10 * i));
        } else {
            const BYTE *src = row + x * 4;
            bool swap = f != DXGI_FORMAT_R8G8B8A8_UNORM && f != DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
            dst[0] = src[swap ? 2 : 0]; dst[1] = src[1]; dst[2] = src[swap ? 0 : 2];
        }
    }

    void finish(Context *ctx, uint64_t time) {
        if (!pending.copy || time == pending.when) return;
        auto &p = pending;
        auto resource = reinterpret_cast<ID3D11Resource*>(p.copy);
        D3D11_MAPPED_SUBRESOURCE data{};
        if (candidates[p.index].id == p.id && fresh(time, p.when, 500000)) {
            const HRESULT result = ID3D11DeviceContext_Map(ctx, resource, 0, D3D11_MAP_READ,
                                                           D3D11_MAP_FLAG_DO_NOT_WAIT, &data);
            if (result == DXGI_ERROR_WAS_STILL_DRAWING) { ++shared->stats.busy; return; }
            if (SUCCEEDED(result)) {
                auto &tile = shared->tiles[p.index];
                InterlockedIncrement(&tile.sequence);
                for (unsigned y=0; y < thumb_h; ++y) {
                    const auto *row = static_cast<BYTE*>(data.pData)
                        + ((2*y+1)*p.h / (2*thumb_h)) * data.RowPitch;
                    for (unsigned x=0; x < thumb_w; ++x)
                        pixel(row, (2*x+1)*p.w/(2*thumb_w), p.format, tile.rgba[y][x]);
                }
                tile.captured = p.when;
                candidates[p.index].received = p.when;
                ++tile.samples;
                InterlockedIncrement(&tile.sequence);
                ++shared->stats.samples;
                ID3D11DeviceContext_Unmap(ctx, resource, 0);
            } else ++shared->stats.errors;
        }
        release(p.copy);
        p = {};
    }

    bool upload(Context *ctx, const Command &cmd, DXGI_FORMAT source) {
        const auto format = (source == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB ||
                             source == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB ||
                             source == DXGI_FORMAT_B8G8R8X8_UNORM_SRGB)
                            ? DXGI_FORMAT_R8G8B8A8_UNORM_SRGB : DXGI_FORMAT_R8G8B8A8_UNORM;
        if (displayed.sequence == cmd.sequence && front.format == format) return true;
        if (!back.prepare(device, format)) {
            ++shared->stats.errors;
            return false;
        }
        D3D11_MAPPED_SUBRESOURCE data{};
        auto *resource = reinterpret_cast<ID3D11Resource*>(back.pixels);
        if (FAILED(ID3D11DeviceContext_Map(ctx, resource, 0, D3D11_MAP_WRITE_DISCARD, 0, &data))) {
            ++shared->stats.errors;
            return false;
        }
        for (unsigned y = 0; y < height; ++y)
            std::memcpy(static_cast<BYTE*>(data.pData) + y*data.RowPitch, shared->pixels[y], width*4);
        ID3D11DeviceContext_Unmap(ctx, resource, 0);
        MemoryBarrier();
        if (sequence() != cmd.sequence) {
            ++shared->stats.interrupted;
            return false;
        }
        std::swap(front, back);
        displayed = cmd;
        ++shared->stats.uploaded;
        return true;
    }

    static LONG sequence() {
        return *reinterpret_cast<const volatile LONG*>(&shared->command.sequence);
    }

    // A transient odd marker directly following a complete frame is not a
    // release. Never hold through an intervening stop or a new screen ID.
    static bool publishingAfter(LONG last) {
        return last > 0 && sequence() == (last == 0x7ffffffe ? 1 : last + 1);
    }

    void render(Context *ctx, UINT start, UINT count, View *const *views) {
        auto &stats = shared->stats;
        ++stats.calls;
        if (ID3D11DeviceContext_GetType(ctx) != D3D11_DEVICE_CONTEXT_IMMEDIATE) {
            ++stats.deferred;
            original(ctx, start, count, views);
            return;
        }
        const uint64_t time = frameTime.load(std::memory_order_acquire);
        if (time != epoch || ctx != immediate) {
            epoch = time;
            Device *current{};
            ID3D11DeviceContext_GetDevice(ctx, &current);
            if (device && current != device && fresh(time, lastCopy, 1800000)) {
                release(current);
                original(ctx, start, count, views);
                return;
            }
            if (current != device) {
                clear();
                device = current;
                cookie = now();
            } else release(current);
            immediate = ctx;
            finish(ctx, time);
        }
        View *list[D3D11_COMMONSHADER_INPUT_RESOURCE_SLOT_COUNT];
        bool changed = false;
        for (UINT i = 0; i < count; ++i) {
            View *view = views[i];
            list[i] = view;
            if (!view || view == front.view || view == back.view) continue;
            int n = identify(view, time);
            if (n < 0) continue;
            auto &candidate = candidates[n];
            auto &tile = shared->tiles[n];
            if (candidate.last != time) {
                candidate.last = time;
                tile.seen = time;
            }
            ++tile.uses;
            Command cmd{};
            const bool stable = read(shared, cmd) || read(shared, cmd);
            if (!stable) {
                if (!publishingAfter(displayed.sequence)) continue;
                cmd = displayed;
            }
            const uint64_t clock = now();
            if (!active(cmd, clock)) continue;
            const bool use = selected(cmd, candidate.id, clock);
            // Prioritise the original GPS image even while streaming, so that
            // screen switches can be detected without sampling our own pixels.
            if (!pending.copy && time > lastCopy + 23000) {
                const bool priority = use || cmd.preferred == candidate.id;
                const bool discover = cmd.mode == 1 && time > candidate.copied + 1450000;
                if ((priority && time > candidate.copied + 200000) || discover)
                    sample(ctx, view, static_cast<unsigned>(n), time);
            }
            if (!use || !fresh(clock, candidate.received, 2500000)) continue;
            const bool held = !stable || !upload(ctx, cmd, candidate.format);
            if (held) {
                // A newer complete command wins, including release, discovery
                // and target changes. A partial update cannot extend the lease.
                Command latest{};
                if (read(shared, latest)) {
                    if (!selected(latest, candidate.id, now())) continue;
                } else if (!publishingAfter(cmd.sequence)) continue;
            }
            const auto drawn = now();
            if (!front.view || !selected(displayed, candidate.id, drawn)) continue;
            list[i] = front.view;
            changed = true;
            stats.last_draw = drawn;
            stats.last_target = candidate.id;
            stats.last_sequence = displayed.sequence;
            if (held) ++stats.held;
            ++stats.substitutions;
        }
        original(ctx, start, count, changed ? list : views);
    }
} graphics;

void STDMETHODCALLTYPE draw(Context *ctx, UINT start, UINT count, View *const *views) {
    users.fetch_add(1);
    if (enabled.load(std::memory_order_acquire) && views && count &&
        count <= D3D11_COMMONSHADER_INPUT_RESOURCE_SLOT_COUNT && TryAcquireSRWLockExclusive(&access)) {
        graphics.render(ctx, start, count, views);
        ReleaseSRWLockExclusive(&access);
    } else {
        original(ctx, start, count, views);
    }
    users.fetch_sub(1);
}

bool attach() {
    // Use the SDK's named D3D11 interface on a temporary device. No Prism3D
    // addresses, binary signatures, input hooks or modifications to the EXE.
    Device *probe{};
    Context *ctx{};
    if (FAILED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                 D3D11_SDK_VERSION, &probe, nullptr, &ctx))) return false;
    binding = reinterpret_cast<void*>(ctx->lpVtbl->PSSetShaderResources);
    release(ctx);
    release(probe);
    if (MH_Initialize() != MH_OK) return false;
    if (MH_CreateHook(binding, reinterpret_cast<void*>(&draw),
                      reinterpret_cast<void**>(&original)) != MH_OK ||
        MH_EnableHook(binding) != MH_OK) {
        MH_Uninitialize();
        binding = nullptr;
        original = nullptr;
        return false;
    }
    return true;
}

void close_display() {
    enabled.store(false);
    if (shared) {
        shared->stats.ready = 0;
        if (binding && original) {
            MH_DisableHook(binding);
            while (users.load()) SwitchToThread();
            MH_RemoveHook(binding);
            MH_Uninitialize();
        }
        original = nullptr;
        binding = nullptr;
        graphics.clear();
        UnmapViewOfFile(shared);
        shared = nullptr;
    }
    if (mapping) { CloseHandle(mapping); mapping = nullptr; }
}

SCSAPI_VOID tick(scs_event_t event, const void *, scs_context_t) {
    if (!shared) return;
    if (event == SCS_TELEMETRY_EVENT_paused) driving = false;
    if (event == SCS_TELEMETRY_EVENT_started) driving = true;
    auto &stats = shared->stats;
    stats.running = driving;
    ++stats.ticks;
    DWORD pid{};
    GetWindowThreadProcessId(GetForegroundWindow(), &pid);
    Command cmd{};
    const bool stable = read(shared, cmd) || read(shared, cmd);
    const auto time = now();
    // The SDK tick can coincide with the 1.3 MB publisher copy. Do not
    // disable the entire game frame on a busy read. The draw still validates
    // the command, target and original capture timestamp for every binding.
    if (!driving || pid != GetCurrentProcessId()) lastHeartbeat = 0;
    else if (stable) lastHeartbeat = active(cmd, time) ? cmd.heartbeat : 0;
    const bool allow = fresh(time, lastHeartbeat, max_age);
    frameTime.store(time, std::memory_order_release);
    enabled.store(allow, std::memory_order_release);
}
} // namespace

SCSAPI_RESULT scs_telemetry_init(scs_u32_t version, const scs_telemetry_init_params_t *base) {
    if (!base || version != SCS_TELEMETRY_VERSION_1_01 || shared) return SCS_RESULT_unsupported;
    auto *p = static_cast<const scs_telemetry_init_params_v101_t*>(base);
    if (!p->common.game_id || std::strcmp(p->common.game_id, SCS_GAME_ID_EUT2))
        return SCS_RESULT_unsupported;
    driving = false;
    lastHeartbeat = 0;
    const DWORD pid = GetCurrentProcessId();
    wchar_t name[96]{};
    swprintf_s(name, L"Local\\EUCarAssister.Screen.v1.%lu", pid);
    mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                 0, sizeof(Display), name);
    if (!mapping || GetLastError() == ERROR_ALREADY_EXISTS) {
        close_display();
        return SCS_RESULT_generic_error;
    }
    shared = static_cast<Display*>(MapViewOfFile(mapping, FILE_MAP_READ | FILE_MAP_WRITE,
                                                 0, 0, sizeof(Display)));
    if (!shared || !attach()) {
        p->common.log(SCS_LOG_TYPE_warning, "EUCarAssister SR: D3D11 unavailable, native GPS unchanged");
        close_display();
        return SCS_RESULT_generic_error;
    }
    for (auto ev: {SCS_TELEMETRY_EVENT_paused, SCS_TELEMETRY_EVENT_started,
                   SCS_TELEMETRY_EVENT_frame_start}) {
        if (p->register_for_event(ev, tick, nullptr) != SCS_RESULT_ok) {
            close_display();
            return SCS_RESULT_generic_error;
        }
    }
    shared->stats.pid = pid;
    shared->stats.version = protocol;
    shared->stats.ready = 1;
    p->common.log(SCS_LOG_TYPE_message, "EUCarAssister SR: optional D3D11 cab display ready (no input)");
    return SCS_RESULT_ok;
}

SCSAPI_VOID scs_telemetry_shutdown() { close_display(); }
