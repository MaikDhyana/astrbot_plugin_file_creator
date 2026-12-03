# AI 文件生成器 · astrbot_plugin_file_creator

让 AI 直接「把内容做成文件」发到 QQ：Word、Excel、PPT、PDF、长图、压缩包，以及 150+ 种文本 / 代码 / 配置格式。

你对机器人说：

> 帮我写一份《2024 年度总结》发我，要做成 Word，要有数据表格
> 把这个月的开销整理成 Excel 发我
> 把这段话做成图片发我
> 把刚才的分析导出成 PDF

AI 会自动调用本插件的工具，生成文件并直接发到当前会话。**能做短视频（带 AI 配音），做不了的格式（音频、exe、旧版 .doc 等）会如实告诉并给出替代方案**，不会假装成功。

<img src="docs/preview.png" width="300" alt="预览">

## 30 秒看懂

**不装它**：机器人甩给你一大段文字，你自己复制进 Word、调格式、插表格、再转 PDF。
**装了它**：说一句「做成 Word 发我」，文件直接躺在聊天窗口里。

| 你说的话 | 拿到的东西 |
|---|---|
| 帮我写份年度总结发我，要做成 Word | `.docx`：标题分级、表格、列表、代码块、引用全还原 |
| 这个月开销整理成 Excel | `.xlsx`：多工作表、表头配色、首行冻结、列宽自适应 |
| 把这段内容做成 PPT | `.pptx`：`#` 标题自动分页，带封面页 |
| 把刚才的分析导出成 PDF | `.pdf`：A4 排版、自动分页、页码 |
| 做成图片 / 短视频 | `.png` 长图（三种主题）/ `.mp4` 竖屏配音视频 |

**纯本地产出，内容不出你自己的服务器**：文档和图片是手写 OOXML / PDF，不调任何付费转换 API；
唯一需要联网的只有视频配音（edge-tts），没网会自动退成无声视频，不影响出片。

---

## 支持的格式

### 文档（自动排版）

| 格式 | 说明 |
|---|---|
| `.docx` | Word 文档，标题分级 / 列表 / 表格 / 代码块 / 引用全部还原 |
| `.xlsx` | Excel 表格，Markdown 表格自动转多工作表，首行冻结、表头配色、列宽自适应 |
| `.pptx` | PowerPoint，`# 标题` 自动分页，支持封面页与表格 |
| `.pdf` | PDF，A4 排版、自动分页、页码 |

### 视频（新增）

`.mp4` `.mov` —— 把文字或图片做成**竖屏卡片短视频**：

- 分镜式：每个镜头一句话 / 一张图，渐变背景 + 半透明圆角卡片 + 装饰点 + 柔和光斑
- 三种配色：`light` 浅色 / `dark` 深色 / `vivid` 紫蓝渐变（最出效果）
- 动画：`zoom` 缓慢推近（每帧都在动）/ `fade` / `typewriter` / `slide`
- 多镜头时底部有进度点
- **等待提示**：预计超过 12 秒时，先回一句「视频生成中，预计需要 XX 秒，请耐心等待…」
- **AI 配音**：每句台词用 edge-tts 合成语音，自动按语音时长调整镜头节奏，合成 AAC 音轨
  - 音色可选 female / male / girl / boy
  - 每句语音用 mutagen **精确测量时长**，镜头时长与语音严格对齐（误差 1 帧内）
  - 没网或没装 edge-tts 时自动退成无声视频，不影响生成
- 有 ffmpeg 时输出 H.264 MP4（手机 QQ 直接播放）
- **没有 ffmpeg 时自动降级为动图 GIF**，并说明原因

ffmpeg 探测会**实际执行一次 `-version`** 来确认可用，不只看文件是否存在。
Android 上 `/data/local/tmp/ffmpeg` 默认是 700 权限，app 身份读不到也执行不了，
需要先 `chmod 755 /data/local/tmp/ffmpeg`；部分系统还会被 SELinux 拦下，
这时 `/文件自检` 会直接写出原因。

生成 3 个镜头的视频大约 4~8 秒（720×1280@24fps）。

#### 没有 ffmpeg 也能出 MP4（Termux 桥接）

Android 10+ 禁止 app 执行沙盒外的可执行文件，所以即使手机里装了 ffmpeg，
AstrBot 通常也用不了。解法是让 Termux 当代工：

1. Termux 里装依赖并启动服务：

```bash
pkg install ffmpeg python
cp /sdcard/Download/termux_ffmpeg_server.py ~/
python ~/termux_ffmpeg_server.py
```

2. 插件配置里「Termux 编码服务」填 `http://127.0.0.1:8765`（留空会自动探测）

3. 之后 AstrBot 把渲染好的帧发给 Termux，Termux 用 ffmpeg 编码成 MP4 传回来

服务脚本在插件目录里也有一份（`termux_ffmpeg_server.py`），只依赖标准库和 ffmpeg。
想让它常驻可以用 `nohup python ~/termux_ffmpeg_server.py > ~/ffmpeg.log 2>&1 &`。

**两个必须做的设置**（否则 Termux 一进后台就被冻结，插件连过去收不到响应）：

```bash
termux-wake-lock          # 申请唤醒锁
```

设置 → 应用 → Termux → 电池 → **无限制**

实测（v2.4.0 优化后，720×1280@20fps、12 秒视频）：**3.7 秒**完成渲染 + 编码。

优化细节：
- zoom 动效改成 12 档预缩放，渲染 31.9ms/帧 → 14.4ms/帧
- 粒子层直接在帧上 RGBA 混合，省掉每帧 2.7MB 透明层
- 配音按句缓存（`tts_cache/`），改一版只重合成改动过的句子：6 秒 → 0.01 秒
- 每次生成额外附一张封面图（不带进度点和页脚的干净帧）

### 图片

`.png` `.jpg` `.jpeg` `.webp` `.bmp` `.gif` `.tiff` `.ico`

支持浅色 / 深色主题，超长内容自动分页成多张长图，代码块、表格（带网格线）、引用都有对应样式。

### 压缩包

`.zip` `.tar` `.tgz` —— 一次请求里可以打包多个文件，自动保留目录结构并拦截路径穿越。

### 文本 / 代码 / 配置（150+ 种，原样写出）

- 通用：`.txt` `.md` `.log` `.rst` `.adoc` `.org` `.tex` `.bib` `.rtf` `.svg`
- 数据：`.json` `.jsonl` `.yaml` `.yml` `.toml` `.ini` `.cfg` `.conf` `.env` `.xml` `.csv` `.tsv` `.srt` `.ass` `.vtt` `.lrc` `.ics` `.vcf` `.m3u`
- 网页前端：`.html` `.css` `.scss` `.js` `.mjs` `.ts` `.tsx` `.jsx` `.vue` `.svelte`
- 编程语言：`.py` `.java` `.kt` `.c` `.h` `.cpp` `.cs` `.go` `.rs` `.rb` `.php` `.lua` `.swift` `.dart` `.scala` `.r` `.jl` `.sh` `.ps1` `.bat` `.sql` `.proto` `.graphql` 等
- 工程配置：`.tf` `.dockerfile` `.gitignore` `.editorconfig` `.htaccess`

> 完整清单见 `filegen/caps.py`。未知扩展名会按纯文本落盘，并在结果里标注。

### 明确不支持（会提示原因）

> 视频不是「不支持」——`.mp4` / `.mov` 是**支持生成**的，见上面「视频」一节。
> 这里列的是**真的做不了**的：音频（mp3/wav/flac…）、可执行程序（exe/apk/dll/so…）、
> 系统镜像（iso/dmg…）、设计源文件（psd/ai/sketch/dwg…）、
> 旧版 Office（.doc/.xls/.ppt，建议改 .docx/.xlsx/.pptx）、数据库文件（.db/.sqlite，建议改 .sql）、字体文件。
>
> 另外 `.avi/.mkv/.webm` 这类容器暂不支持，请用 `.mp4`。

---

## 安装

### 方式零：插件市场（推荐）

AstrBot WebUI → 插件 → 插件市场，搜索「**AI 文件生成器**」，点安装即可。

### 方式一：WebUI 上传

1. 打开 AstrBot WebUI（手机泡泡版默认 `http://127.0.0.1:6185`）
2. 左侧「插件」→ 右上角「安装插件」→ 选择 `astrbot_plugin_file_creator.zip`
3. 安装后点插件卡片上的刷新/重载按钮

### 方式二：手动复制

把整个 `astrbot_plugin_file_creator` 目录放进 AstrBot 的 `data/plugins/` 下，重启或在 WebUI 里重载插件。

### 依赖与字体

插件**内置了一份中文字体**（子集化的文泉驿微米黑，GBK 全字集 + 扩展 A，2.8 万字符，约 3MB，Apache-2.0 许可），
系统字体全都不可用时自动启用，保证 PDF / 图片里的中文不会是方块。

`requirements.txt` 只声明两个真正需要的依赖，AstrBot 安装插件时会自动 `pip install`：

```
reportlab    # PDF
python-pptx  # PPT
```

`docx` / `xlsx` / `zip` / 压缩包 / 全部文本格式都是**纯标准库实现**，零依赖；
`Pillow` 由 AstrBot 本体提供，插件不声明它，避免和核心的版本要求冲突。

**即使依赖装不上，插件依然能正常工作**：

- `.docx` / `.xlsx` / `.zip` / 全部文本格式：**纯标准库实现，零依赖**
- `.pdf`：四层降级——图片渲染（reportlab 封装）→ 图片渲染（Pillow 直出）→ reportlab 文本模式 → 纯标准库渲染。最后一层直接解析 TrueType 字体、按用到的字形做子集化，再以 CIDFontType2 嵌入，**连 Pillow 和 reportlab 都没有也能出中文 PDF**（几页文档约 120KB）
- `.pptx`：没装 python-pptx 时该格式不可用，会如实告知

---

## 配置项

WebUI → 插件 → 配置：

| 配置 | 默认 | 说明 |
|---|---|---|
| `enable_tool` | 开 | 是否注册 AI 工具（关掉就只能用命令） |
| `enable_command` | 开 | 是否启用 `/发文件`、`/做视频`、`/清理` 等命令 |
| `enable_prompt_hint` | 开 | 用户要文件时自动给 AI 补一句能力提示，提高工具触发率 |
| `max_size_mb` | 30 | 单个文件发送上限，超过则不发送并提示 |
| `image_width` | 1080 | 生成图片的宽度（像素） |
| `image_theme` | light | 图片主题：`light` / `dark` |
| `cleanup_hours` | 6 | 多少小时后清理生成的临时文件，0 不清理 |
| `font_path` | 空 | 自定义中文字体路径，留空自动探测 |
| `pdf_vector` | 关 | PDF 是否用矢量渲染。关闭时用图片渲染，中文 100% 正常；开启后文字可复制，但手机上容易出现方框 |
| `ffmpeg_path` | 空 | 生成 MP4 需要 ffmpeg，留空自动探测。没有 ffmpeg 时视频降级为 GIF |
| `voice_enabled` | 开 | AI 配音，需要联网。失败自动退成无声视频 |
| `voice_name` | female | 音色：female / male / girl / boy，共 10 种 |
| `video_fps` | 20 | 视频帧率。15 更快更小，24 最流畅 |

---

## 使用

### 对话（推荐）

直接对 AI 提需求，触发条件由 AI 判断：

```
帮我写一份会议纪要发我，Word 格式，要有参会人员和待办表格
把下面这些数据做成 Excel：2024 年每月销售额……
这段朋友圈文案帮我做成图片，要高级一点的
刚才那份报告再导出一份 PDF
```

### 命令（兜底，AI 没走工具时用）

```
/发文件 报告.docx # 标题
正文内容，支持 Markdown 表格和列表

# 只给主题：AI 自动展开成 4~6 个镜头的脚本
/做视频 圆的周长怎么算

# 自己写分镜：每行一个镜头
/做视频 三个存钱习惯
工资到账先存 20%
想要和需要分开记账
一年后会感谢现在的自己

/文件格式      查看支持的格式清单
/文件自检      字体与依赖检查，会直接发一张测试图 + 测试 PDF
/文件测试      逐格式真实生成一次，一条命令看清哪些格式当前环境可用
/清理          清空插件生成的所有文件（仅管理员）
/清理 状态     只看占用空间，不删
```

（命令里第一段是文件名，后面全部是内容）

---

## 工作原理

1. AI 判断需要产出文件 → 调用工具 `create_and_send_file`
2. 工具拿到 `filename` / `content` / `title` / `files`
3. 按扩展名分派到对应生成器：`content` 先按 Markdown 解析成结构化块，再渲染进 docx / xlsx / pptx / pdf / 图片；纯文本类直接写盘
4. 生成结果落到 `data/plugin_data/astrbot_plugin_file_creator/files/`
5. 通过 `Comp.File` 消息段发到当前会话，返回一句结果给 AI，AI 再回复用户

文件发送走 AstrBot 的 `File` 组件：

图片渲染的 PDF 用 reportlab 封装为标准 PDF（图片以 XObject 嵌入），手机阅读器兼容性比 Pillow 直出更好。

- 配置了 `callback_api_base`（面板「其他配置」）时，AstrBot 会自动把文件转成 HTTP 链接再发，**跨机器 / Docker 分离部署也能发**
- 没配置时走本地绝对路径，要求 AstrBot 与 QQ 协议端（NapCat / Lagrange）在同一台机器

---

## 常见问题

**Q：AI 只说「好的，文件已发送」但没有文件？**

A：说明 AI 没有真正调用工具。检查：
1. 插件是否已启用、是否加载成功（WebUI 插件页看得到）
2. 当前使用的 LLM 供应商是否支持工具调用（function calling），部分本地模型或旧模型不支持
3. 对话用的是否为 agent 模式，`provider_settings` 里是否开启了工具调用

**Q：文件发送失败 / 对方收不到？**

A：
- 私聊发文件给陌生人可能受 QQ 风控限制，先加好友
- 群文件需要机器人在群里有上传权限
- 手机泡泡版与 NapCat 不在同一台机器时，请配置 `callback_api_base`，否则协议端读不到本地路径
- 文件过大：QQ 对群文件有上限，调小 `max_size_mb` 或让 AI 精简内容

**Q：PDF / 图片里的中文变成方块？**

A：发 `/文件自检`，机器人会回一份诊断报告，并直接发一张测试图和测试 PDF：

- 如果测试图是方块 → 系统字体无法渲染中文，报告里会写「当前字体：无」。在配置里把 `font_path` 填成报告里列出的任意一个 ✓ 字体路径即可
- 如果测试图正常、只有旧 PDF 方块 → 那是旧版本生成的文件，重新生成一次就好

插件探测字体的方式是真渲染「中」「国」两个字比对像素，缺字形（方块）的字体不会被采用，所以不会出现「加载成功但显示方块」的情况。实在找不到字体时会明确报错，而不是产出一张方块图。

**Q：能生成视频吗？**

A：**能。** `filename` 填 `.mp4`，用 `scenes` 写分镜就能生成竖屏短视频，
还能加 AI 配音（配置里 `voice_enabled` 打开）。具体要求：

- 需要 ffmpeg 编码：手机上没有的话在 Termux 里跑 `termux_ffmpeg_server.py`，
  插件会自动连过去（见上面「没有 ffmpeg 也能出 MP4」）
- 完全没有 ffmpeg 时降级成动图 GIF，不会失败
- 每句台词会自动合成语音，镜头时长与语音严格对齐

命令用法：`/做视频 圆的周长怎么算`（只给主题，AI 自动写分镜）

**Q：能生成 mp3 / exe 吗？**

A：不能。音频需要真实声音素材（配音除外，那是接的在线 TTS），
可执行程序需要编译产物，都没法从文字凭空生成。插件会明确拒绝并给替代建议。

**Q：生成的文件存在哪？会占满空间吗？**

A：在 `data/plugin_data/astrbot_plugin_file_creator/files/`，默认 6 小时后自动清理，可用 `cleanup_hours` 调整或置 0 关闭。

---

## 目录结构

```
astrbot_plugin_file_creator/
├── main.py              # 插件入口：LLM 工具 + 命令 + 发送
├── metadata.yaml        # 插件元信息
├── _conf_schema.json    # WebUI 配置表单
├── requirements.txt     # 可选依赖
├── filegen/             # 纯 Python 生成器（不依赖 AstrBot，可单独测试）
│   ├── assets/          # 内置兜底中文字体（子集文泉驿微米黑，Apache-2.0）
│   ├── mdparse.py       # 轻量 Markdown 解析
│   ├── docxgen.py       # 纯标准库 OOXML 生成 Word
│   ├── xlsxgen.py       # 纯标准库 OOXML 生成 Excel
│   ├── pdfgen.py        # reportlab PDF + 图片封装
│   ├── pdfraw.py        # 纯标准库 PDF（解析 TTF + 字体子集化，零第三方依赖）
│   ├── pptxgen.py       # python-pptx 演示文稿
│   ├── imagegen.py      # Pillow 文字转长图（混排字体、表格、代码块）
│   ├── videogen.py      # 视频渲染与编码（MP4 / GIF）
│   ├── videoenv.py      # ffmpeg 探测
│   ├── zipgen.py        # zip / tar / tgz
│   ├── textgen.py       # 文本类写出、Markdown→HTML/CSV
│   ├── caps.py          # 格式能力登记表
│   └── fonts.py         # 跨平台中文字体探测
└── tests/               # 生成器与插件集成测试
```

## 关于作者

- GitHub：<https://github.com/MaikDhyana>
- B 站：<https://space.bilibili.com/3546811396524862>
- 爱发电（打赏 / 定制）：<https://afdian.com/a/MaikDhyana>

插件有问题、想要新格式、想让插件对接你自己的系统，都可以来找我。

> **插件完全免费**：下载、安装、使用都不要钱，功能没有任何限制。
> 爱发电那个链接纯属自愿——觉得顺手再给，不给也照样用，两个版本一模一样。

## 许可

MIT
