# EUCarAssister 车载 SR

本机的 Windows x64 版欧卡 2 **1.62.4.2s**（构建 `25ba9cb527ff`）已在 DirectX 11、2560 × 1440 HDR、当前 MAN 原厂中控布局下实测。由玩家驾驶，助手仅观察。显示插件可独立卸载。使用入口见 [README](README.md)。

## PrismTextureStreamer 如何替换 GPS

检查了 [Baldywaldy09/PrismTextureStreamer 的固定提交](https://github.com/Baldywaldy09/PrismTextureStreamer/tree/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4)。以下链接均指向该版本。

1. [菜单中添加 GPS](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/menu/menu.cpp#L73-L88) 时，将 `/vehicle/truck/share/gps.tobj` 与 `/home/PrismTextureStreamer/gps.tobj` 配对。64 × 2048 是用于识别占位纹理的特殊尺寸。原车屏的实际渲染尺寸要单独确认。
2. [引擎纹理加载队列](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/prism/memserver_texture_queue.cpp#L13-L53) 在资源加载时查找对应路径，目标存在且已选择画面源时改用占位资源。[屏幕可见性代码](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/dllmain.cpp#L28-L126) 还依赖 Prism3D 内部实现。
3. [Direct3D 纹理创建逻辑](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/dx11/CreateTexture2D.cpp#L15-L64) 根据占位尺寸、BC3 格式、资源用途、初始数据和 mip 数筛选目标，改为可写的动态 RGBA 纹理，保存它的引用。
4. [画面源选项](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/menu/menu.cpp#L328-L337) 可选择 Windows Graphics Capture 或旧版窗口捕获路径。[WGC 实现](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/sources/wgc_window.cpp#L139-L176) 读取窗口帧并转换通道。[Present 回调](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/dx11/present.cpp#L83-L98) 触发 [逐帧写入](https://github.com/Baldywaldy09/PrismTextureStreamer/blob/fdf7a874f1bc7bf956ad9cb96ff84e3f0143a6e4/PrismTextureStreamerFB/dx11/CreateTexture2D.cpp#L68-L126)，按目标行距和尺寸更新像素。游戏材质负责透视与遮挡。

### 对 1.62.4.2s 的判断

上游队列代码仍标注 1.60。本机对安装文件的只读核对中，队列、GPS 和仪表相关的部分特征仍能找到，自定义屏相关的一处未匹配。匹配结果无法证明内部结构仍然兼容，单独的自定义屏差异也不能证明 GPS 路径已失效。上游 [问题 #18](https://github.com/Baldywaldy09/PrismTextureStreamer/issues/18) 有更新后失效的报告，不能据此推断所有版本。未在本机加载上游 DLL。

所查源码树中未见独立的项目许可文件和 GPS 占位素材。因此只参考动态纹理更新的思路，独立编写本项目的显示插件。没有克隆或改造上游仓库，也不需要替换游戏目录内的地图、材质、存档或可执行文件。

## 本项目的实现

- **生成画面**　沿用窗口采集、openpilot、ETS2LA 和车辆遥测。[车载渲染器](euca/cabview.py) 使用已有的 [SR 场景](euca/sr.py) 生成 768 × 432 RGBA 帧。只绘制模型结果和仪表信息，不把整个助手窗口或前视缩略图送进中控屏。车道与车辆仍是视觉估计，可能漏检或误判。
- **找到中控**　[显示插件](native/screen.cpp) 由 SCS SDK 加载，通过 MinHook 在当前进程的 D3D11 像素着色器绑定资源时观察纹理。对候选纹理异步采样，只把 192 × 108 的缩略图放入本机共享内存。仪表和中控都是 1024 × 512、sRGB、11 级 mip 的资源，尺寸不足以区分。实际观察到两者的编号不同，程序每次启动重新识别。
- **防止误替换**　[布局判断](euca/cab.py) 检查地图背景、青色车标和右侧深色面板。只有唯一候选在两次不同采样中匹配，才授权替换。候选冲突或不再匹配时回到原图。标识与游戏资源生命周期绑定。切换车辆、修改导航皮肤或升级游戏后，可能需要重新适配。
- **嵌进车内**　按 MAN 的纹理方向垂直翻转 SR，映射到原导航区域。右侧装饰区沿用当前原纹理的缩略图，细节可能变软。路线顾问打开时，尽量将关键信息移向左侧。游戏仍可能遮住屏幕右缘。插件仅在对应的 D3D11 绘制调用中换用独立纹理视图，原始地图继续更新，仪表盘和独立路线顾问不参与替换。
- **恢复原图**　[共享内存](euca/screen.py) 按游戏进程隔离，[协议](native/screen_wire.h) 只传像素、目标标识、时序和状态。专用启动器锁定仅观察。助手在失焦、暂停、检测到车外视角、数据过期或断开时停止刷新。软件侧要求分析帧年龄小于 250 ms，原生端对画面与心跳分别执行 300 ms 超时检查。即使助手突然停止，游戏恢复绘制时也不会持续使用陈旧的 SR。
- **限制**　仅用于单机 DX11 环境。D3D11 拦截属于额外的图形插件功能，SCS 遥测接口本身没有提供中控绘图 API。其他图形插件可能冲突。未验证其他卡车、修改后的内饰、其他图形后端、联机或后续游戏版本。未使用游戏内存中的道路或交通参与者数据来替代视觉判断。

## 初版游戏内验证

2026-12-18，游戏由玩家操作。通过 Windows Graphics Capture 直接检查游戏窗口，关闭桌面叠加。截图中原车仪表、中控 SR 和右下角路线顾问均显示 74 km/h，车道和车模出现在中控屏内。中控屏的透视和右下角界面的遮挡关系由游戏处理。

| 检查 | 观察到的结果 |
| --- | --- |
| 行驶中启用和关闭 | 两次独立检查均看到了动态 SR，释放显示或取消勾选后原车地图重新出现。仪表和路线顾问保留 |
| 专用启动器连续采样 | 45.1 秒内，车速 74–89 km/h，插件上传 574 帧，平均约 12.7 帧/秒，记录到 0 个图形错误 |
| 刷新间隔抽查 | 384 次读取中，377 次距最近一次替换绘制不超过 220 ms，另 7 次超过。存在短时刷新不连续 |
| 控制隔离 | 抽查到的接管状态均为关闭，助手的转向、油门、制动输出均为零 |
| 独立验证 | D3D11 测试设备验证目标纹理切换、原图恢复和超时。离线检查覆盖同尺寸仪表、歧义、过期数据、仅观察约束和独立卸载保护 |

上传帧率反映车载 SR 的实际更新频率。它与游戏帧率、画面到显示的全程延迟、模型识别准确率是不同指标。识别能力另见 [驾驶回放记录](README.md#本机驾驶回放验证)。

## 中控屏间歇闪回地图

旧版有两种能复现的情况。助手正在写 SR 像素时，插件有时把未完成的一帧当作停止显示的指令。反过来，游戏正在写入 GPS 缩略图时，助手有时把暂时读不到的缩略图当成屏幕已经消失，重新搜索目标。这两种情况都能短暂露出原车地图。此前测得的平均更新频率本身无法说明每次闪烁的原因。

修订版用两张 D3D11 纹理交替更新。后台纹理写完并通过序号校验之后才交换，写入期间继续显示同一屏幕上一张有效的完整画面。缩略图更新中会短暂重试，缺少同步遥测时不续期。保持原有的 250 ms 和 300 ms 时限，主动关闭、失焦、暂停、目标冲突仍会恢复原图。

**独立测试，游戏保持关闭**　用本机 D3D11 设备进行 120 次绘制，刻意安排 12 次重叠写入。旧版显示 12 次原图，修订版显示 0 次原图。另用模拟的 SDK 事件配合实际 GPU 执行 1,500 次绘制，1,000 次写入重叠均保住上一帧。还核对了中断写入时的像素完整性、卡住后超时、失焦、暂停及关闭。缩略图并发读写另用本地共享内存模拟。修订版尚未在行驶中复测。

如需进一步定位，可比较 [显示状态](native/screen_wire.h) 中的 `held` 和 `interrupted` 计数。前者记录继续显示上一帧的绑定次数，后者记录复制途中发现序号变化而放弃的上传次数。两者均按显示插件会话累计，不等于肉眼可见的闪烁次数。

## 编译、检查与卸载

玩家包与源码版的 `setup.cmd` 已自动处理三个插件，卸载请用原目录的 `uninstall.cmd`。以下仅供源码开发者手动调试显示插件。需要基础遥测插件提供同步状态，安装两项前都要完全退出游戏。

```powershell
.\.venv\Scripts\python.exe -B -E -s -m euca.build_screen
.\.venv\Scripts\python.exe -B -E -s -m euca.plugin install
.\.venv\Scripts\python.exe -B -E -s -m euca.plugin install --screen
.\.venv\Scripts\python.exe -B -E -s -m euca.plugin status --screen
```

[构建脚本](euca/build_screen.py) 单独构建 `build\euca_screen.dll`，校验固定版本的 [MinHook 源码](https://github.com/TsudaKageyu/minhook/tree/c3fcafdc10146beb5919319d0683e44e3c30d537) 压缩包。依赖许可见 [MinHook](native/MINHOOK_LICENSE.txt) 和 [SCS SDK](native/SCS_LICENSE.txt)。显示插件安装位置为游戏目录下的 `bin\win_x64\plugins\euca_screen.dll`。遇到同名不同内容的 DLL 时，安装器会停止，保留原文件。

**恢复原车导航** 只需关闭助手或取消 **车载 SR**。如果要移除插件，完全退出欧卡 2，打开助手 **设置 → 车载 SR 显示 → 卸载插件**，也可执行以下命令。`--screen` 只选择显示插件，保留 `euca_ets2.dll`。

```powershell
.\.venv\Scripts\python.exe -B -E -s -m euca.plugin remove --screen
```

如果更新后设置中显示 **版本不同**，先核对文件来源。需要手动停用时，在游戏完全退出后，仅将已确认的 `euca_screen.dll` 移出 `plugins` 目录，保留其他插件。
