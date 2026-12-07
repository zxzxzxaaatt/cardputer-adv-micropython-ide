# Cardputer ADV —— MicroPython Shell + MP3 播放器（完整源码）

> 这是一个**自包含、可直接编译**的完整固件源码仓库：M5Stack Cardputer ADV（ESP32-S3）上的
> MicroPython 交互式 Shell，集成了命令面板入口的 **MP3 播放器**（终端风格 UI）。
>
> 本仓库把散落的核心、板级配置、C 插件、Python 应用和构建脚本整合到一处，**不依赖任何固定绝对路径**，
> 可直接推送到 GitHub 后在任意装有 ESP-IDF v5.4.2 的机器上编译。

---

## 1. 项目是什么

| 项目 | 说明 |
|---|---|
| 目标硬件 | M5Stack **Cardputer ADV**（ESP32-S3，LCD 用 GPIO33-37，**无 SPIRAM**） |
| 系统内核 | **MicroPython v1.29.0**（上游 commit `0fd6c573`，2026-08-24） |
| ESP-IDF | **v5.4.2** |
| 交叉编译器 | xtensa-esp-elf **GCC 14.2.0**（ESP-IDF v5.4 配套） |
| 应用 | MicroPython Shell（命令面板 / 编辑器 / 文件管理 / 输入法）+ MP3 播放器 |
| 界面 | 中文版（`modules/`）与英文版（`modules_intl/`）两套冻结应用；**默认交付中文版** |
| 烧录 | app 固件烧到 `0x10000`；另有 `bootloader.bin`(`0x0`)、`partition-table.bin`(`0x8000`) |

---

## 2. 总体架构（分层）

```
┌─────────────────────────────────────────────────────────────┐
│ 应用层  Python（冻结进固件，import 即用）                       │
│   shell.py      Shell 主循环、模态层调度、on_mp3() 入口         │
│   ide.py        命令面板，"MP3 播放器" 命令 -> on_mp3()         │
│   mp3app.py     MP3 播放器：终端风格 UI、文件浏览、解码任务供数 │
│   dev.py/_boot.py/UI.py/Editor.py/...  Shell 基础设施           │
│   cjktext.py/cjkfont.py/ime.py/pydata.py  中文显示与拼音输入法   │
├─────────────────────────────────────────────────────────────┤
│ C 插件层  USER_C_MODULES（本仓库 usermods/）                    │
│   mp3player/modmp3dec.c   minimp3 解码 + 独立任务 + I2S 输出    │
│   st7789_mpy/st7789/*     ST7789 屏驱 / framebuf / 多边形 / 图片│
│   nekoedit/modnekoedit.c  C 绘图内核（默认关闭，Python 绘制）    │
├─────────────────────────────────────────────────────────────┤
│ 移植/板级层  micropython/ports/esp32/                           │
│   boards/M5STACK_CARDPUTER_ADV(_INTL)/ 板配置/分区表/manifest    │
│   main.c / mphalport.c 中嵌入 neko_heap 内存看门狗               │
│   esp32_common.cmake 编入 neko_heap.c                           │
├─────────────────────────────────────────────────────────────┤
│ 核心层  micropython/（py/ extmod/ drivers/ lib/ tools/ ...）     │
│   MicroPython v1.29.0 官方内核 + 必要的子模块                    │
└─────────────────────────────────────────────────────────────┘
```

**冻结（freeze）机制**：Python 应用不是在运行时从文件系统加载，而是通过 `boards/*/manifest.py`
里的 `freeze("$(PORT_DIR)/modules")` 在编译期编译成 `.mpy` 固化进固件。改 Python 代码后必须**重新编译固件**才生效。

---

## 3. 目录构成

```
CardputerADV_MP3_Source/
├── README.md                 ← 本文件，总体框架介绍
├── 编译说明.md                ← 环境搭建 + 编译 + 烧录步骤
├── build.sh                  ← 中文版编译脚本（路径自适应）
├── build_en.sh               ← 英文版编译脚本（路径自适应）
├── micropython/              ← 【核心】完整 MicroPython v1.29.0 源码树
│   ├── py/ extmod/ drivers/ shared/ tools/ tests/ docs/ ...
│   ├── lib/                  ← 必需子模块（berkeley-db-1.xx / micropython-lib / libm 等）
│   └── ports/esp32/
│       ├── boards/
│       │   ├── M5STACK_CARDPUTER_ADV/       ← 中文板：manifest/分区表/sdkconfig
│       │   └── M5STACK_CARDPUTER_ADV_INTL/  ← 英文板
│       ├── modules/          ← 【实际编译的中文 Python 应用】（freeze 源）
│       ├── modules_intl/     ← 【实际编译的英文 Python 应用】（freeze 源）
│       ├── main.c / mphalport.c / neko_heap.c / esp32_common.cmake
│       └── ...
├── usermods/                 ← 【C 插件】USER_C_MODULES 入口
│   ├── allmods/micropython.cmake   ← 顶层聚合：include 下面三个
│   ├── mp3player/            ← MP3 解码器（本项目的重点）
│   │   ├── modmp3dec.c       ← MicroPython 模块实现 + I2S 输出 + selftest()
│   │   ├── minimp3.h         ← 单头文件 minimp3 解码器
│   │   └── micropython.cmake
│   ├── st7789_mpy/st7789/    ← ST7789/framebuf/polygon/mpfile/png/jpg
│   └── nekoedit/             ← C 绘图内核
├── application/              ← 【副本，便于阅读/修改】Python 应用源码
│   ├── python_cn/            ← 与 micropython/ports/esp32/modules 内容相同
│   └── python_en/            ← 与 modules_intl 内容相同
│   ⚠ 修改时以 ports/esp32/modules* 为准（那才是 freeze 源），本目录仅方便查看。
└── boards/                   ← 【副本】板级定义，便于查看
```

---

## 4. MP3 播放器：数据流与集成点

### 启动链（命令面板入口）
1. `ide.py` 命令列表含 `("MP3 播放器", "mp3")`，按键 `m`/选中触发 `self.host.on_mp3()`。
2. `shell.py::on_mp3()`：`gc.collect()` → `import mp3app` → 构造 `MP3App(...)` → 设为模态层 `self.mp3`。
3. 模态期间 `shell.Draw/OnKBE` 优先转给 `mp3app`；主循环每帧调用 `mp3app.Tick()` 驱动解码/刷新。
4. 退出：`_OnMP3Exit()` 关闭功放、停止解码任务、释放资源、`self.mp3 = None`。

### 音频数据流
```
/sd/music/*.mp3
   │ Python: mp3app.Tick() -> self.fp.read(FEED_SZ=2048) 读取文件块
   ▼
mp3dec.feed(data)          C: 环形缓冲 -> 独立 FreeRTOS 解码任务
   │ minimp3 解码为 48kHz 16bit 立体声 PCM
   ▼
I2S_TX (通道 built from I2S_NUM_1)
   │ BCLK=GPIO41, WS=GPIO43, DOUT=GPIO42, MCLK 不接
   ▼
ES8311 (I2C 地址 0x18, 9 条寄存器初始化序列 _ES_INIT)
   │ MCLK 取自 BCLK（寄存器 0x01=0xBF，ADV 无 MCLK 引脚）
   ▼
NS4150B 功放（DAC 输出驱动使能 0x13=0x10 + 耳机座硬件开关，无 AMP_EN 引脚）
   ▼
扬声器 / 耳机（插耳机时扬声器被耳机座机械开关自动断开，软件不读任何检测脚）
```

### 关键常量 / 函数（都在 `mp3app.py`）
- `FEED_SZ = 2048`：每次喂给解码器的字节数。
- `_ES_INIT` / `_ES_OFF`：ES8311 初始化 / 掉电寄存器序列（与 espp CardputerAdvCodec 一致）。
- `_es_init(i2c)`：先读芯片 ID（0xFD=0x83 / 0xFE=0x11）确认 I2C 通路，再写序列并回读校验，失败原因会显示在底栏。
- **已删除** `_AMP_EN=46` / `_amp_init()` / `_amp_sync()` / `_amp_off()`：ADV 的 G46 是 ES8311 的 ASDOUT（麦克风数据），不是功放使能；G17 在官方 pinmap 里未使用，也不存在 HP_DET。把 G46 当 GPIO 输出驱动会与 codec 数据脚对顶。
- `mp3dec.init()`：初始化 I2S + 解码任务，返回 `True/False`（内存不足时软失败，不崩溃）。
- `mp3dec.selftest()`：**硬件自检音**——绕过解码器，直接往 I2S 写约 1.2 秒 440Hz 正弦波，用于定位"无声"问题在硬件通路还是解码层。
- UI：`root@cardputer:~$ mp3` 标题、`> ls /sd/music` 文件列表、`[PLAYING]/[STOPPED]` 状态、ASCII 进度条（终端风格）。

### 按键
`空格` 播放/暂停 · `[` `]` 切歌 · `-` `+` 音量 · `O` 输出标记 · `Esc` 退出。

---

## 5. 依赖关系与版本（务必匹配）

| 依赖 | 版本 | 获取方式 |
|---|---|---|
| ESP-IDF | v5.4.2 | `git clone -b v5.4.2 --recursive https://github.com/espressif/esp-idf.git` |
| ESP-IDF Python 依赖 | 见 `$IDF_PATH/tools/requirements/requirements.core.txt` | `pip install -r ...`；若 `idf-component-manager` 版本冲突，用官方 constraints 固定 |
| xtensa-esp-elf 工具链 | 14.2.0（ESP-IDF v5.4 配套） | `$IDF_PATH/install.sh`，或 ESP-IDF Tools Installer |
| MicroPython 子模块 | 已随本仓库提供必需部分 | `lib/berkeley-db-1.xx`、`lib/micropython-lib` 等已在树内 |
| ESP-IDF 组件管理器依赖 | tinyusb-espressif 等 | 首次编译由 idf.py 自动拉取到 `ports/esp32/managed_components/`（需联网 GitHub） |

> **编译关键开关**：`-D MICROPY_ROM_TEXT_COMPRESSION=OFF`
> 原因：中英双语 QSTR 在开启 ROM 文本压缩时会触发重复定义链接错误，必须关闭。

---

## 6. 编译与烧录（速查）

```bash
# 1. 装好 ESP-IDF v5.4.2 并加载环境
. $IDF_PATH/export.sh

# 2. 编译中文版（默认交付版）
cd 本仓库根目录
./build.sh
# 产物：micropython/ports/esp32/build/micropython.bin （+ bootloader、partition-table）

# 3. 烧录（app 到 0x10000；全新设备三件套一起烧）
esptool.py -p <串口> write_flash \\
  0x0       build/bootloader/bootloader.bin \\
  0x8000    build/partition_table/partition-table.bin \\
  0x10000   build/micropython.bin
```

详见 `编译说明.md`。

---

## 7. 已知限制 / 接手提示

- **无法在 x86 上验证声音**：音频输出只能在真机 Cardputer ADV 上确认。若"无声"，用 `mp3dec.selftest()` 的自检音定位：有"滴"声=硬件通路正常、查解码/数据流；无"滴"声=查 I2S/ES8311/功放硬件。
- **改 Python 必须重编**：应用是冻结进固件的，改 `.py` 后需重新 `./build.sh`，不是拷文件到设备。
- **两份 Python 副本**：`application/` 是阅读副本，`micropython/ports/esp32/modules*` 才是编译源，改后者（或改完同步）。
- **无 SPIRAM**：不要启用 esp32 board 的 spiram 配置（板配置里已特意移除），LCD 引脚与 Octal-SPIRAM 冲突。
- **NEKO_C_DRAW 默认关闭**：`Editor.py/Text.py` 里 `_USE_C_DRAW=False` 走纯 Python 绘制；`nekoedit` C 模块仍须链接（否则内建模块表 undefined reference）。

---

## 8. 许可证

MicroPython 核心为 MIT 许可证（见 `micropython/LICENSE`）；第三方子模块各自遵循其许可证
（`usermods/st7789_mpy`、`mp3player/minimp3.h` 等）。本项目在其之上做的移植与集成代码可自由使用与修改。
