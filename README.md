# Cardputer ADV 中文 MicroPython IDE（v12 多词库）

给 **M5Stack Cardputer ADV**（ESP32-S3 / 16MB Flash / 240×135 屏）用的中文 MicroPython IDE 固件。

本版包含：文件树、语法高亮编辑器、终端、问题面板、命令面板、中文拼音输入法、英语单词模块（1000 词 / 10 个词库）。

> 工程名仍带 `MP3`，但本版为了给中文输入法和单词模块留内存，**没有编译 MP3 解码器**。终端执行 `mp3` / `play` 会提示“本固件不含播放器”。

---

## 一、下载

### 完整源码

- [source/](./source/)：可在 GitHub 直接浏览的完整源码目录
- [CardputerADV_MP3_v12_完整源码_2026-12-06.zip](./CardputerADV_MP3_v12_完整源码_2026-12-06.zip)：一次下载的完整工程，11,363 个文件，解压约 162MB

解压或浏览 `source/` 都可以得到 `application/`、`micropython/`、`boards/`、`usermods/`、`build.sh`、`word/` 和发布说明。

### 固件与词库

- M5Launcher 专用 app-only（2,049,152 字节，0x10000）：  
  https://aka.doubaocdn.com/s/nsptUj5zxJ
- 网页 / M5Burner 全量包（merged，0x0）：  
  https://aka.doubaocdn.com/s/dzhVv10dqq
- 英语单词包（10 份 / 1000 词 / 78,376 字节）：  
  https://aka.doubaocdn.com/s/PO7tKq6DUF
- 最新发布包（固件 + 词库 + README + 封面）：  
  https://aka.doubaocdn.com/s/w1LM2cqBP1
- 详细发布说明：  
  https://aka.doubaocdn.com/s/OTlHF4u5gA

---

## 二、烧录：先选对包

| 文件 | 用途 | 地址 |
|---|---|---|
| `firmware_merged_0x0.bin` | 网页烧录 / M5Burner / 不装 M5Launcher | **0x0** |
| `ShellMicroPythonShell_CN_MP3_0x10000.bin` | 已装 M5Launcher，只更新应用 | **0x10000** |

网页 / M5Burner 参数：

- 芯片：**ESP32-S3**
- Flash：**16MB**，**DIO**，**80MHz**
- 地址：**0x0**
- 文件：`firmware_merged_0x0.bin`

**不要把 0x10000 的 app 包传给网页烧录器**；也不要把 merged 包放进 M5Launcher 的 App 槽。两者不能混用。

merged 包已经包含 bootloader（0x0）、分区表（0x8000）、应用（0x10000），自带完整开机链。

> 说明：以上结论来自分区表、`flash_args`、`esptool image_info` 和 merged 包内偏移比对；没有在物理实机上做网页烧录验证。发给别人前建议先实烧一台。

---

## 三、第一次使用：SD 卡

1. SD 卡用 **FAT32**，插到 Cardputer ADV。
2. 在卡根目录建 `word/`，即 **`/sd/word`**。
3. 把 `words01.txt`～`words10.txt` 直接放在这一层。
4. 编码 **UTF-8 无 BOM**，每行一个词条：

```text
abandon vt. 放弃；抛弃；遗弃 / n. 放任；无拘束
ability n. 能力；才能；本领
absorb vt. 吸收；吸引；理解；使专心
```

格式：`英文 + 空格 + 词性 + 中文释义`，多词性/多义用 ` / ` 分隔。

限制：

- 每个 `.txt` 最多 **200 词 / 48KB**，单行不超过 **400 字节**。
- 路径只能填 **ASCII**，不支持中文路径。
- 填文件夹（`/sd/word`）才会扫描同层全部 `.txt` 并支持多词库切换；填单个 `.txt` 只加载一本。

---

## 四、主要功能

- 中文 MicroPython IDE：编辑器、文件树、终端、问题面板、命令面板。
- 中文拼音输入法：`Fn` 单击切中/英，`Tab` 翻候选，`1–9` 直选，`Enter/空格` 上屏。
- 语法高亮：关键字黄、字符串绿、注释灰、数字橙、内置函数青、类名洋红、变量蓝、参数暗青、模块暗黄、装饰器暗紫、`self/cls` 暗洋红、魔术名暗红、运算符红。
- **含中文/非 ASCII 的行整行不做高亮**（8px ASCII + 16px 汉字混排会错列宽），中文仍正常显示。
- 代码补全：灰色 ghost 文本，英文模式且前缀 ≥2 字符触发，`Tab` 接受；补关键字/常量/内置函数/类型/异常、当前文件已出现的名字、点号后的固定标准库成员表。
- 语法检查 9 类：缺冒号、缺逗号、缺空格、未声明变量、括号/引号不匹配、缩进混用、全角标点、条件里用 `=`、关键字拼写可疑。
- 英语单词：背单词、按字母/中文释义查词、`Opt` 切词库、查不到自动试下一本。

---

## 五、常用快捷键

> Cardputer ADV 没有独立方向键：`Fn+;` 上、`Fn+,` 左、`Fn+.` 下、`Fn+/` 右；`Fn+反引号` 是 Esc，`Fn+Backspace` 是 Del。

| 快捷键 | 作用 | 注意 |
|---|---|---|
| `Ctrl+Tab` | 在编辑器 / 终端 / 侧栏 / 问题面板之间切焦点 | **只切已经打开的面板**；顺序为编辑器 → 终端 → 侧栏 → 问题面板 |
| `Ctrl+B` | 开/关文件侧栏 | 终端里按也会被 IDE 拦截 |
| `Ctrl+反引号` / `Ctrl+J` | 终端 关 → 半屏 → 全屏 → 关 | 打开后要 `Ctrl+Tab` 切进去才能输入 |
| `Ctrl+R` | 运行当前文件 | 有未保存修改会先保存 |
| `Ctrl+S` | 保存 | 没文件名会弹“另存为” |
| `Ctrl+N` | 新建 | **直接清空编辑区，先保存** |
| `Ctrl+P` | 命令面板 | 可进英语单词、终端、问题面板、主题、亮度等 |
| `Ctrl+E` | 问题面板开/关 | 焦点在终端时不抢，终端里 `Ctrl+E` 是行尾 |
| `Ctrl+K` | 下一处问题 | 焦点在终端时不抢，终端里是删到行尾 |
| `Ctrl+Q` | 退出 IDE 回引导页 | 会保存光标/布局 |
| `Opt+方向键` | 选文本 | 本机唯一选区方式 |
| `Ctrl+C/X/V` | 复制/剪切/粘贴 | 编辑器先选中；终端 `Ctrl+C` 是中断 REPL |
| `Fn` 单击 | 中/英输入切换 | 组词时 `Tab` 翻候选，`Enter/空格` 上屏 |

终端专用：`Ctrl+A` 行首、`Ctrl+D` EOF、`Ctrl+L` 清屏、`Ctrl+U` 清空行、`Ctrl+W` 删词。

---

## 六、源码结构与编译

```text
application/python_cn/      中文 IDE 应用层
micropython/                MicroPython 上游 + 端口
boards/M5STACK_CARDPUTER_ADV/  板级配置、分区表
usermods/allmods/           内置 C 模块
build.sh                    构建脚本
word/                       10 份词库
```

编译依赖：ESP-IDF v5.4.2、`MICROPY_BOARD=M5STACK_CARDPUTER_ADV`、`MICROPY_ROM_TEXT_COMPRESSION=OFF`。完整步骤见 `source/编译说明.md` 与 `source/README_v12_发布说明.md`。

> 根目录 ZIP 和 `source/` 目录内容一致：`source/` 用来在线浏览，ZIP 用来一次下载完整工程。

---

## 七、注意

- 网页烧录必须用 merged 0x0；M5Launcher 必须用 app-only。
- 本版没有 MP3 解码器。
- 中文行不高亮是设计限制，不是故障。
- 单词路径必须是文件夹才能多词库；单文件只能单本。
