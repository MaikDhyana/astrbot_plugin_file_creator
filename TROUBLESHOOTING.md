# 排查指南：PDF / 图片中文显示异常

按顺序做，基本三步就能定位。

---

## 第 1 步：确认装的是最新版

打开 AstrBot 面板 → 插件页 → 找到「AI 文件生成器」卡片，看版本号。

- 显示 **v1.4.x** → 继续第 2 步
- 显示更早的版本 / 没有版本号 → **安装没生效**

安装没生效的常见原因：

1. AstrBot 对同名插件不会自动覆盖，需要先在插件页**卸载**旧版，再安装新包
2. 安装后没有点插件卡片上的**重载/刷新**按钮，内存里还是旧代码
3. zip 解压后目录嵌套了一层（变成 `plugins/xxx/astrbot_plugin_file_creator/`），导致识别不到

正确的目录结构必须是这样：

```
data/plugins/astrbot_plugin_file_creator/
├── main.py
├── metadata.yaml
├── _conf_schema.json
├── requirements.txt
└── filegen/
```

如果看到 `data/plugins/astrbot_plugin_file_creator/astrbot_plugin_file_creator/main.py`，就是嵌套错了，把内层目录的内容挪到外层。

---

## 第 2 步：跑自检

在 QQ 里对机器人发：

```
/文件自检
```

会收到 4 个东西：

1. 诊断报告（文字消息）
2. `文件自检报告.txt`
3. `字体测试.png`
4. `字体测试.pdf`

---

## 第 3 步：对着报告看结论

### 情况 A：测试图片中文正常，测试 PDF 也正常

生成链路没问题。你之前看到的方框是很早以前生成的文件，重新让 AI 生成一次即可。

QQ 聊天记录里的文件不会自动更新，别翻旧文件对照。

### 情况 B：测试图片中文正常，但测试 PDF 方框

PDF 封装环节的问题。请把测试 PDF 转发给开发者，附上报告里的这几行：

```
Pillow x.x.x
依赖：reportlab✓ ...
PDF 模式：...
```

### 情况 C：测试图片就是方框

报告里会有这两行，对应处理：

```
内置兜底字体：✗ 缺失或不可用
当前字体：无 ✗
```

说明连插件自带的字体都没加载成功，通常是 Pillow 本身有问题。检查：

1. 报告里的 `Pillow x.x.x` 版本号，低于 8.0 会有兼容问题（插件已做兼容，但仍有风险）
2. 面板「终端」里执行 `python -c "from PIL import ImageFont; print(ImageFont.__file__)"`，确认 Pillow 能正常导入
3. 在插件配置里手动填 `font_path`，值用报告里任意一个带 ✓ 的路径

### 情况 D：报告里「当前字体」是某个系统字体，但测试图仍然方框

说明该字体通过了字形检测但实际渲染失败，属于极端情况。处理方式：在配置里把 `font_path` 填成：

```
内置
```

（留空也可以，插件会自动回退）——然后重载插件再看。

---

## 手动指定字体

配置项 `中文字体路径`，常见可填值：

| 设备 | 路径 |
|---|---|
| 小米 / Android | `/system/fonts/NotoSansCJK-Regular.ttc` |
| 部分 Android | `/system/fonts/DroidSansFallback.ttf` |
| 小米 | `/product/fonts/MiSansVF.ttf` |
| Linux | `/usr/share/fonts/truetype/wqy/wqy-microhei.ttc` |
| Termux | `/data/data/com.termux/files/usr/share/fonts/wqy-microhei.ttc` |

填了之后记得重载插件。填错的字体不会导致崩溃，插件会打警告并继续自动探测。

---

## PDF 的两种模式

| 模式 | 配置 | 特点 |
|---|---|---|
| 图片渲染（默认） | `PDF 矢量渲染` = 关 | 中文绝对正常，文件稍大，文字不可复制 |
| 矢量渲染 | `PDF 矢量渲染` = 开 | 文字可复制、文件小，但依赖能嵌入的中文字体，手机上容易出方块 |

**手机上建议保持关闭。** 打开后如果找不到能嵌入的中文字体，会自动退回图片渲染。
