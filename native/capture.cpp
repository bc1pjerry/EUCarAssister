// Single-owner, non-blocking HWND capture. Python owns the returned byte buffer.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <roapi.h>
#include <d3d11.h>
#include <dxgi1_6.h>
#include <DirectXPackedVector.h>
#include <array>
#include <cmath>
#include <winrt/base.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <cstring>
#include <memory>

namespace cap = winrt::Windows::Graphics::Capture;
namespace dx = winrt::Windows::Graphics::DirectX;
using winrt::com_ptr;
using winrt::check_hresult;
using namespace Windows::Graphics::DirectX::Direct3D11;
using Surface = dx::Direct3D11::IDirect3DDevice;
namespace {
using Format = dx::DirectXPixelFormat;
bool hdr_enabled(HWND window, ID3D11Device *device) {
    const auto screen = MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST);
    com_ptr<IDXGIDevice> dxgi;
    com_ptr<IDXGIAdapter> adapter;
    if (FAILED(device->QueryInterface(dxgi.put())) || FAILED(dxgi->GetAdapter(adapter.put()))) return false;
    for (UINT i=0; ; ++i) {
        com_ptr<IDXGIOutput> output;
        if (FAILED(adapter->EnumOutputs(i,output.put()))) return false;
        auto advanced = output.try_as<IDXGIOutput6>();
        DXGI_OUTPUT_DESC1 desc{};
        if (advanced && SUCCEEDED(advanced->GetDesc1(&desc)) && desc.Monitor==screen)
            return desc.ColorSpace == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020;
    }
}

// scRGB spans well beyond 1.0. Map the entire half-float domain once, so
// texture readback and conversion only cost three indexed loads per pixel.
const auto &tone_map() {
    static const auto table = [] {
        std::array<unsigned char,65536> lut{};
        for (unsigned i=0; i<0x7c00; ++i) {
            const float v = DirectX::PackedVector::XMConvertHalfToFloat(static_cast<uint16_t>(i))/2.45f;
            const float y = v*(1+v/6)/(1+v);
            lut[i] = y >= 1 ? 255 : static_cast<unsigned char>(255*std::pow(y,1/2.2f)+.5f);
        }
        return lut;
    }();
    return table;
}
}

class WindowReader {
    HWND window;
    DWORD process;
    bool hdr = false;
    Format format = Format::B8G8R8A8UIntNormalized;
    com_ptr<ID3D11Device> device;
    com_ptr<ID3D11DeviceContext> context;
    com_ptr<ID3D11Texture2D> staging;
    Surface surface{nullptr};
    cap::GraphicsCaptureItem target{nullptr};
    cap::Direct3D11CaptureFramePool frames{nullptr};
    cap::GraphicsCaptureSession session{nullptr};
    winrt::Windows::Graphics::SizeInt32 size{};

    bool valid() const {
        DWORD current = 0;
        return GetWindowThreadProcessId(window, &current) != 0 && current == process;
    }

public:
    WindowReader(HWND hwnd, DWORD pid) : window(hwnd), process(pid) {
        if (!valid() || !cap::GraphicsCaptureSession::IsSupported()) winrt::throw_hresult(E_INVALIDARG);
        auto interop = winrt::get_activation_factory<cap::GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
        check_hresult(interop->CreateForWindow(window, winrt::guid_of<cap::GraphicsCaptureItem>(),
                                               winrt::put_abi(target)));
        check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
                      D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
                      device.put(), nullptr, context.put()));
        com_ptr<IInspectable> wrapper;
        check_hresult(CreateDirect3D11DeviceFromDXGIDevice(device.as<IDXGIDevice>().get(), wrapper.put()));
        surface = wrapper.as<Surface>();
        size = target.Size();
        hdr = hdr_enabled(hwnd,device.get());
        if (hdr) {
            format = Format::R16G16B16A16Float;
            tone_map();
        }
        frames = cap::Direct3D11CaptureFramePool::CreateFreeThreaded(surface, format, 2, size);
        session = frames.CreateCaptureSession(target);
        try { session.IsCursorCaptureEnabled(false); } catch (const winrt::hresult_error&) {}
        session.StartCapture();
    }

    ~WindowReader() noexcept {
        try { if (session) session.Close(); } catch (...) {}
        try { if (frames) frames.Close(); } catch (...) {}
    }

    bool is_hdr() const { return hdr; }

    // 0 = no present, 1 = frame, 2 = resize output buffer, 3 = size changed.
    int read(unsigned char *dest, size_t bytes, int *width, int *height, int64_t *ticks) {
        if (!valid()) return -1;
        if (IsIconic(window)) return 0;
        auto frame = frames.TryGetNextFrame();
        if (!frame) return 0;
        // Skip queued presents. Bound work even when the renderer is faster.
        if (auto newer = frames.TryGetNextFrame()) frame = newer;
        auto n = frame.ContentSize();
        if (n.Width <= 0 || n.Height <= 0 || n.Width > 16384 || n.Height > 16384) return -2;
        *width = n.Width;
        *height = n.Height;
        if (n.Width != size.Width || n.Height != size.Height) {
            frame.Close();
            staging = nullptr;
            size = n;
            frames.Recreate(surface, format, 2, size);
            return 3;
        }
        const size_t row = static_cast<size_t>(size.Width) * 4;
        if (!dest || bytes < row * size.Height) return 2;
        *ticks = frame.SystemRelativeTime().count(); // QPC, in units of 100 ns
        com_ptr<ID3D11Texture2D> texture;
        check_hresult(frame.Surface().as<IDirect3DDxgiInterfaceAccess>()->GetInterface(
                      __uuidof(ID3D11Texture2D), texture.put_void()));
        D3D11_TEXTURE2D_DESC desc{};
        texture->GetDesc(&desc);
        if (desc.Width < UINT(n.Width) || desc.Height < UINT(n.Height)
            || desc.Format != (hdr ? DXGI_FORMAT_R16G16B16A16_FLOAT : DXGI_FORMAT_B8G8R8A8_UNORM)) return -3;
        if (!staging) {
            desc.Width = n.Width;
            desc.Height = n.Height;
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = desc.MiscFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            check_hresult(device->CreateTexture2D(&desc, nullptr, staging.put()));
        }
        const D3D11_BOX box{0, 0, 0, UINT(n.Width), UINT(n.Height), 1};
        context->CopySubresourceRegion(staging.get(), 0, 0, 0, 0, texture.get(), 0, &box);
        D3D11_MAPPED_SUBRESOURCE src{};
        check_hresult(context->Map(staging.get(), 0, D3D11_MAP_READ, 0, &src));
        for (int i = 0; i < n.Height; ++i) {
            const auto *in = static_cast<unsigned char*>(src.pData) + i*src.RowPitch;
            auto *out = dest + i*row;
            if (!hdr) {
                std::memcpy(out,in,row);
                continue;
            }
            const auto &lut = tone_map();
            auto *pixel = reinterpret_cast<const uint16_t *>(in);
            for (int j=0; j<n.Width; ++j, pixel+=4, out+=4) {
                out[0]=lut[pixel[2]];
                out[1]=lut[pixel[1]];
                out[2]=lut[pixel[0]];
                out[3]=255;
            }
        }
        context->Unmap(staging.get(), 0);
        return 1;
    }
};

extern "C" __declspec(dllexport) HRESULT open_capture(HWND window, DWORD pid, WindowReader **out) {
    if (!out) return E_POINTER;
    *out = nullptr;
    const HRESULT hr = RoInitialize(RO_INIT_MULTITHREADED);
    if (FAILED(hr)) return hr;
    try {
        *out = new WindowReader(window, pid);
        return S_OK;
    } catch (...) {
        RoUninitialize();
        return winrt::to_hresult();
    }
}

extern "C" __declspec(dllexport) int read_capture(WindowReader *r, unsigned char *dest, size_t len,
                                                 int *w, int *h, int64_t *stamp) {
    if (!r || !w || !h || !stamp) return -1;
    try { return r->read(dest, len, w, h, stamp); }
    catch (...) { return winrt::to_hresult(); }
}

extern "C" __declspec(dllexport) int capture_hdr(WindowReader *r) {
    return r && r->is_hdr();
}

extern "C" __declspec(dllexport) void close_capture(WindowReader *r) {
    if (r) { delete r; RoUninitialize(); }
}
