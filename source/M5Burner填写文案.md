# M5Burner「上传固件」逐项填写

> 直接按下面每一项复制粘贴。发布前把「项目链接」和文末的源码 ZIP 占位替换成真实链接。

## 固件名称

```text
Cardputer ADV 中文 MicroPython IDE（多词库 v12）
```

## 固件类型

选 **工具**。

## 适配设备

选 **Cardputer ADV**；如果列表里只有 Cardputer，选 ADV / ESP32-S3 16MB 的对应项。

## 固件描述（Markdown）

```markdown
# Cardputer ADV 中文 MicroPython IDE（v12 多词库）

给 M5Stack Cardputer ADV（ESP32-S3 / 16MB Flash）用的中文 MicroPython IDE。
自带文件树、语法高亮编辑器、终端、问题面板、命令面板、中文拼音输入法和英语单词模块。

## 烧录

- 网页 / M5Burner：选 `firmware_merged_0x0.bin`，地址 **0x0**，Flash 16MB、DIO、80MHz。
- 已装 M5Launcher：选 `ShellMicroPythonShell_CN_MP3_0x10000.bin`，地址 **0x10000**。
- **不要**把 0x10000 的 app 包传给网页烧录器，否则烧完不开机。

## 单词库

把 `words01.txt`～`words10.txt` 放到 SD 卡 `/sd/word/`，每份 100 词，UTF-8 无 BOM。
进入 `Ctrl+P` → `英语单词`，默认路径 `/sd/word`，按 Enter 读取。
每个 txt 最多 200 词 / 48KB；多词库放同一文件夹，`Opt` 手动切库，查不到会自动试下一本。

## 常用快捷键

- `Ctrl+Tab`：在编辑器/终端/侧栏/问题面板之间切焦点（必须先打开面板）
- `Ctrl+B`：开关文件侧栏
- `Ctrl+反引号` 或 `Ctrl+J`：终端 关/半屏/全屏
- `Ctrl+R`：运行；`Ctrl+S`：保存；`Ctrl+N`：新建（会清空，先保存）
- `Ctrl+P`：命令面板；`Ctrl+E`：问题面板；`Ctrl+K`：下一处问题
- `Ctrl+Q`：退出 IDE 回引导页
- `Opt+方向键`：选文本；`Ctrl+C/X/V`：复制/剪切/粘贴（编辑器，先选中）
- `Fn` 单击：中/英输入；组词时 `Tab` 翻候选、`1-9` 直选、`Enter/空格` 上屏、`Esc` 取消
- 无方向键：`Fn+;` 上、`Fn+,` 左、`Fn+.` 下、`Fn+/` 右

## 说明

- 本版未编译 MP3 解码器；终端 `mp3/play` 会提示“本固件不含播放器”。
- 路径弹窗只支持 ASCII，不支持中文路径。
- 详细快捷键、注意事项、源码编译见发布包内 `README_发布说明.md`。

源码 ZIP：见“项目链接”。
```

## 版本

```text
v12
```

若表单只接受数字，填 `12.0`。

## 项目链接

```text
（把源码 ZIP 的下载链接填在这里）
```

## 版本说明（Markdown）

```markdown
## v12（2026-12-06）

- 默认词库路径改为 SD 卡 `/sd/word`，自动扫描文件夹内全部 `.txt`。
- 查词支持多词库：当前库无结果自动尝试下一本；`Opt` 手动循环切库。
- 查词中文输入法复刻编辑器候选条：每页 5 个、`Tab` 翻候选、页码、高亮、`1-9` 直选。
- 修复深色主题下单词界面黑字看不见的问题。
- 修复拼音多字词组上屏时 `ord()` 报错、中文只能打拼音的问题。
- 单词数据改为“原始字节 + 行偏移”，每份 100 词，避免内存溢出。
- 保留 v11 的路径弹窗、终端中文输入、IDE 全部快捷键。
```

## 固件包

上传 **`firmware_merged_0x0.bin`**（单文件全量包，已包含 bootloader + 分区表 + 应用）。

**不要**上传 `ShellMicroPythonShell_CN_MP3_0x10000.bin` 作为网页固件包；它只给 M5Launcher 用。

## 可见性

选 **公开**（需要平台审核）；只想先给朋友就选 **私有**，把发布包和源码链接单独发。

## 封面图

优先用 `封面_16x9.png`；表单要求方图时用 `封面_1x1.png`。
