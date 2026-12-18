# GlassPlayer 1.0.0

GlassPlayer 是一款**完全离线**的桌面视频播放器：本地媒体库、视频播放、播放历史与续播、三套运行时主题（白天 / 黑夜 / 森林）、媒体信息编辑、可改键快捷键，以及随程序分发的 FFmpeg 元数据工具。界面遵循随附产品文档中的玻璃质感方向，使用 Qt Widgets 自绘实现。

## 直接运行

绿色包位于：

```text
dist\GlassPlayer\GlassPlayer.exe
```

把整个 `dist\GlassPlayer` 文件夹复制到任意目录即可运行，无需安装 Python、PySide6 或 FFmpeg。程序不会发起任何网络请求，媒体文件只在本地读取。

也可以把视频、文件夹拖到窗口，或用命令行启动并导入 / 播放：

```powershell
.\dist\GlassPlayer\GlassPlayer.exe "D:\Movies\example.mp4"
.\dist\GlassPlayer\GlassPlayer.exe "D:\Movies" --no-autoscan
```

## 开发环境

本项目严格使用以下环境开发与构建：

```text
D:\code\miniforge\pac\envs\sd310\python.exe
Python 3.10.6 · PySide6 6.9.2 · PyInstaller 6.16.0
```

从源码启动（不经过绿色包）：

```powershell
cd D:\code\pythonPlace\pro16neoPlayer
.\run_dev.bat
```

或直接：

```powershell
& "D:\code\miniforge\pac\envs\sd310\python.exe" -m glassplayer
```

## 功能概览

- **媒体库**：多目录递归扫描、显示进度与新增提示、去重、搜索、未看完 / 已看完 / 格式 / 时长 / 目录筛选、排序、卡片封面、右键菜单、拖放导入、单文件导入、目录独立深度。
- **媒体信息**：ffprobe 技术信息、封面自动生成（Qt Multimedia / 内嵌 FFmpeg 抽帧）、内嵌元数据与同名 sidecar 读取、手工编辑标题 / 作者 / 标签 / 简介、重新生成封面、在资源管理器中定位文件。
- **播放页**：H.264 / HEVC / MPEG-4 / WMV / VP8 / VP9 等视频经 Qt Multimedia FFmpeg 后端解码；GIF / WebP 动图原生渲染；悬浮自动隐藏控制栏、进度拖拽、0.5x–3.0x 倍速、音量、静音、循环、原始比例 / 16:9 / 4:3 / 填充裁剪、音轨切换、外挂 SRT / ASS / VTT 字幕与字幕延迟 / 字号、截图、置顶、全屏切换、画面适配。
- **历史与续播**：播放达到 5 秒记录历史；每 5 秒、暂停、关闭或切换视频时保存进度；再次打开显示“继续播放 / 从头开始”提示条，5 秒后自动继续；进度达到 96% 视为已看完，下次自动从头开始；历史按今天 / 昨天 / 本周 / 更早分组，可继续、重播、查看信息、删除单条或清空，不影响源文件。
- **三套主题**：白天 / 黑夜 / 森林即时切换，玻璃透明度三档；不重启、不闪白，切换后所有面板与页面同步刷新。
- **降级与无障碍**：远程桌面 / 无硬件加速 / 检测到性能不佳时自动关闭模糊光效；跟随 Windows“减少动画”设置；键盘焦点环、可访问名称、Tab 导航、Enter / Space 激活。
- **设置**：外观、媒体库与扫描目录、缓存上限、播放行为、可改键快捷键、关于与日志入口；用户数据与日志均保存到本地目录。

### 快捷键（设置页可重新录制）

| 动作 | 默认键 | 动作 | 默认键 |
| --- | --- | --- | --- |
| 播放 / 暂停 | `Space` | 退出全屏 | `Esc` |
| 后退 / 前进 5 秒 | `Left` / `Right` | 截图 | `S` |
| 后退 / 前进 30 秒 | `Shift+Left` / `Shift+Right` | 减速 / 加速 | `[` / `]` |
| 音量 + / - | `Up` / `Down` | 从头播放 | `G` |
| 静音 | `M` | 打开播放历史 | `Ctrl+H` |
| 进入 / 退出全屏 | `F`（另有 `F11`） | 打开文件 | `Ctrl+O` |

播放页单击画面或双击画面：单击暂停 / 播放；双击切换全屏。快捷键冲突时，录制新键会与已有动作自动交换；录制期间 `Esc` 或点击别处取消。快捷键只在播放页生效（`Ctrl+H`、`Ctrl+O` 在媒体库也可用）。

## 数据与日志

- 绿色包优先把 `data` 放在 `GlassPlayer.exe` 同级目录；若该目录不可写，回退到 `%LOCALAPPDATA%\GlassPlayer`。
- 源码运行默认写到项目根目录 `data`；也可用环境变量 `GLASSPLAYER_DATA_DIR` 或 `--data-dir <目录>` 指定。
- `data\glassplayer.db`：媒体库、播放历史、设置、快捷键、扫描日志。SQLite WAL 模式，FTS5 trigram 搜索。
- `data\thumbs\`：自动生成的封面缓存，受缓存上限约束。
- `data\glassplayer.log`：运行日志，可在设置页“关于”中打开日志目录。
- 截图默认保存到 `图片\GlassPlayer`（Windows 图片文件夹下）。

## 绿色包构建

构建脚本默认使用指定环境中的 Python：

```powershell
cd D:\code\pythonPlace\pro16neoPlayer
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Zip
```

产出：

```text
dist\GlassPlayer\GlassPlayer.exe
dist\GlassPlayer-1.0.0-win64.zip
```

构建配置在 `glassplayer.spec`：`onedir` 形式（非 `onefile`），不显示控制台。`bin\ffmpeg.exe` 和 `bin\ffprobe.exe` 会随包放到 `_internal\bin`，供元数据探测与封面抽帧使用。播放器解码使用 PySide6 自带的 Qt Multimedia FFmpeg 插件，不依赖系统安装的解码器或浏览器。

## 测试

测试使用真实 Qt 多媒体后端，覆盖核心链路；建议在构建前运行：

```powershell
cd D:\code\pythonPlace\pro16neoPlayer
$py = "D:\code\miniforge\pac\envs\sd310\python.exe"

& $py -m compileall -q glassplayer
$env:QT_QPA_PLATFORM = "windows"
& $py tests\integration_smoke.py
& $py tests\player_features.py
& $py tests\playback_formats.py
& $py tests\theme_smoke.py
```

- `integration_smoke.py`：启动窗口、导入 7 个示例视频、扫描完成、媒体卡、详情编辑、诊断、热键录制、历史分组、播放页截图。
- `player_features.py`：续播提示、外挂字幕、从头播放、自动连播、历史续播、截图、双击 / F11 全屏、快捷键改绑与交换。
- `playback_formats.py`：示例中 MP4 / HEVC MP4 / AVI / WMV / FLV / GIF / WebP 的实际解码播放。
- `theme_smoke.py`：白天 / 黑夜 / 森林三套主题切换，验证播放中切换不中断且三套界面可读。
- `player_smoke.py`：播放页最小冒烟（offscreen 可运行）。

`sample_media\` 内是程序生成的合成测试画面，仅用于验证格式与自动化测试，不是产品内置素材。

## 目录结构

```text
glassplayer\
  app.py            应用启动、日志、命令行参数
  main_window.py    无边框主窗口、侧栏、页面路由、快捷键、扫描与弹窗
  library_page.py   媒体库（搜索/筛选/排序/卡片网格/扫描条）
  player_page.py    播放页（视频渲染、控制栏、字幕、动图、续播条）
  detail_page.py    媒体信息与编辑
  history_page.py   播放历史
  settings_page.py  设置与快捷键录制
  scan_service.py   扫描队列、缩略图任务、ScanWorker
  metadata.py       ffprobe/ffmpeg 探测、封面、sidecar 元数据
  scanner.py        目录扫描规则
  repository.py     数据库访问与播放历史
  database.py       SQLite schema、FTS5、事务
  widgets.py        玻璃面板、按钮、开关、输入框、Toast 等自绘控件
  theme.py / qss.py 三套主题 token、玻璃背景与样式表
  icons.py          内联 SVG 图标与程序标志
  subtitles.py      SRT / ASS / VTT 解析与外挂字幕发现
  covers.py         封面缓存与清理
  paths.py / settings.py / utils.py / anim.py
tests\              集成、播放特性与格式测试
bin\                随包分发的 ffmpeg / ffprobe
assets\             程序图标（由 tools\make_icon.py 生成）
sample_media\       自动化测试用合成样本
```

## 设计说明与已知限制

- PRD 的技术参考为 libmpv / PyAV / Python 3.12，但指定的 `sd310` 环境中不存在 libmpv、PyAV、Pillow、numpy，Qt 版本为 PySide6 6.9.2、Python 3.10.6。因此本项目采用 **Qt Widgets 全自绘界面 + Qt Multimedia FFmpeg 后端渲染到 `QVideoSink`** 的实现方式；所有离线、交互、视觉与功能指标按 PRD 目标实现。
- 不再使用浏览器 / WebEngine，也不做任何网络请求、更新检查或遥测；日志与设置均只落本地。
- 元数据 / 封面抽取依赖随包的 `ffmpeg.exe` / `ffprobe.exe`；若手动删除 `bin` 且系统 PATH 中也没有这两个工具，播放仍正常，但仅会缺失时长、编码等补充信息与自动封面。
- 真实硬件解码能力取决于 Qt 自带的 FFmpeg 运行时与显卡驱动；设置中的硬件解码开关通过环境变量控制，在下次打开播放器时生效；不可用时自动回退软件解码。
- 截图为播放窗口内当前画面（不含系统窗口边框），PNG 保存；GIF / WebP 动图也可截图。
- 程序图标、界面图标均为项目内自绘 SVG / 代码生成，不依赖外部素材包。

## 离线与许可提示

- 程序不访问网络，不包含广告或遥测；媒体库、封面、历史、设置与日志全部保存在本机。
- PySide6 以 LGPL 方式分发；随包附带的 FFmpeg / ffprobe 来自本机 `ffmpeg version 8.0.1-essentials_build`（gyan.dev），分发时请自行遵循其 LGPL / GPL 许可与源码提供义务；本程序仅通过独立进程调用这两个工具，不修改它们。
