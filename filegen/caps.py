"""文件格式能力登记表。

设计原则：
1. 纯文本/代码类格式零依赖，直接写盘；
2. 常见办公文档（docx/xlsx）用标准库手写 OOXML，保证手机上也能出文件；
3. pdf/pptx/图片依赖可选库，缺库时明确告知而不是静默失败；
4. 明确列出不支持的格式与替代方案，让 AI 能如实回答用户。
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass

# ---------------------------------------------------------------- 纯文本直写

TEXT_EXTS: dict[str, str] = {
    # 通用文本
    "txt": "纯文本",
    "text": "纯文本",
    "log": "日志",
    "md": "Markdown",
    "markdown": "Markdown",
    "mdx": "Markdown",
    # 数据与配置
    "json": "JSON",
    "jsonl": "JSON Lines",
    "ndjson": "JSON Lines",
    "yaml": "YAML",
    "yml": "YAML",
    "toml": "TOML",
    "ini": "INI 配置",
    "cfg": "配置文件",
    "conf": "配置文件",
    "env": "环境变量",
    "properties": "Properties",
    "xml": "XML",
    "plist": "Property List",
    "csv": "CSV 表格",
    "tsv": "TSV 表格",
    "srt": "字幕",
    "ass": "字幕",
    "ssa": "字幕",
    "vtt": "字幕",
    "lrc": "歌词",
    "ics": "日历",
    "vcf": "通讯录名片",
    "m3u": "播放列表",
    "m3u8": "播放列表",
    "reg": "注册表",
    "desktop": "桌面项",
    "service": "systemd 服务",
    "spec": "RPM spec",
    "patch": "补丁",
    "diff": "补丁",
    # 网页与前端
    "html": "网页",
    "htm": "网页",
    "xhtml": "网页",
    "css": "样式表",
    "scss": "样式表",
    "sass": "样式表",
    "less": "样式表",
    "js": "JavaScript",
    "mjs": "JavaScript",
    "cjs": "JavaScript",
    "jsx": "React",
    "ts": "TypeScript",
    "tsx": "React + TS",
    "vue": "Vue 组件",
    "svelte": "Svelte 组件",
    "astro": "Astro 组件",
    # 编程语言
    "py": "Python",
    "pyw": "Python",
    "pyi": "Python 存根",
    "ipynb": "Jupyter Notebook",
    "java": "Java",
    "kt": "Kotlin",
    "kts": "Kotlin Script",
    "c": "C",
    "h": "C/C++ 头文件",
    "cpp": "C++",
    "cc": "C++",
    "cxx": "C++",
    "hpp": "C++ 头文件",
    "hh": "C++ 头文件",
    "cs": "C#",
    "go": "Go",
    "rs": "Rust",
    "rb": "Ruby",
    "php": "PHP",
    "pl": "Perl",
    "pm": "Perl",
    "lua": "Lua",
    "r": "R",
    "swift": "Swift",
    "dart": "Dart",
    "scala": "Scala",
    "groovy": "Groovy",
    "clj": "Clojure",
    "cljs": "ClojureScript",
    "ex": "Elixir",
    "exs": "Elixir Script",
    "erl": "Erlang",
    "hs": "Haskell",
    "ml": "OCaml",
    "jl": "Julia",
    "nim": "Nim",
    "zig": "Zig",
    "v": "V",
    "d": "D",
    "fs": "F#",
    "vb": "Visual Basic",
    "pas": "Pascal",
    "asm": "汇编",
    "sol": "Solidity",
    "m": "Objective-C",
    "mm": "Objective-C++",
    "f90": "Fortran",
    "cob": "COBOL",
    "lisp": "Lisp",
    "scm": "Scheme",
    "rkt": "Racket",
    "el": "Emacs Lisp",
    "tcl": "Tcl",
    "vim": "Vim Script",
    "ahk": "AutoHotkey",
    "ps1": "PowerShell",
    "psd1": "PowerShell 数据",
    "bat": "批处理",
    "cmd": "批处理",
    "sh": "Shell",
    "bash": "Bash",
    "zsh": "Zsh",
    "fish": "Fish",
    "awk": "AWK",
    "sed": "sed",
    # 查询与建模
    "sql": "SQL",
    "graphql": "GraphQL",
    "gql": "GraphQL",
    "proto": "Protobuf",
    "thrift": "Thrift",
    "tf": "Terraform",
    "dockerfile": "Dockerfile",
    # 排版与文档源
    "tex": "LaTeX",
    "bib": "BibTeX",
    "rst": "reStructuredText",
    "adoc": "AsciiDoc",
    "org": "Org-mode",
    "mmd": "Mermaid 图",
    "puml": "PlantUML",
    "dot": "Graphviz",
    "svg": "矢量图",
    "rtf": "RTF 富文本",
    # 其他
    "gitignore": "Git 忽略规则",
    "gitattributes": "Git 属性",
    "editorconfig": "EditorConfig",
    "dockerignore": "Docker 忽略规则",
    "npmrc": "npm 配置",
    "htaccess": "Apache 配置",
}

# ---------------------------------------------------------------- 生成的二进制/结构化文档

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "bmp", "gif", "tiff", "ico"}
VIDEO_EXTS = {"mp4", "mov"}
ARCHIVE_EXTS = {"zip", "tar", "tgz", "tar.gz"}


@dataclass(frozen=True)
class Format:
    ext: str
    label: str
    needs: str = ""  # 需要的第三方模块，空表示零依赖

    def available(self) -> bool:
        if not self.needs:
            return True
        try:
            return importlib.util.find_spec(self.needs) is not None
        except (ImportError, ValueError):
            return False


# 顺序即展示顺序
STRUCTURED: dict[str, Format] = {
    "docx": Format("docx", "Word 文档"),
    "xlsx": Format("xlsx", "Excel 表格"),
    "pptx": Format("pptx", "PowerPoint 演示文稿", needs="pptx"),
    "pdf": Format("pdf", "PDF 文档", needs="reportlab"),
    "png": Format("png", "PNG 图片", needs="PIL"),
    "jpg": Format("jpg", "JPG 图片", needs="PIL"),
    "jpeg": Format("jpeg", "JPEG 图片", needs="PIL"),
    "webp": Format("webp", "WebP 图片", needs="PIL"),
    "bmp": Format("bmp", "BMP 图片", needs="PIL"),
    "gif": Format("gif", "GIF 图片", needs="PIL"),
    "tiff": Format("tiff", "TIFF 图片", needs="PIL"),
    "mp4": Format("mp4", "短视频（H.264）", needs="PIL"),
    "mov": Format("mov", "短视频（QuickTime）", needs="PIL"),
    "zip": Format("zip", "ZIP 压缩包"),
    "tar": Format("tar", "TAR 归档"),
    "tgz": Format("tgz", "TAR.GZ 归档"),
}

# ---------------------------------------------------------------- 不支持（并给出替代建议）

UNSUPPORTED: dict[str, str] = {
    # 旧版 Office 二进制格式
    "doc": "旧版 .doc 无法直接生成，请改为 .docx",
    "xls": "旧版 .xls 无法直接生成，请改为 .xlsx",
    "ppt": "旧版 .ppt 无法直接生成，请改为 .pptx",
    "wps": "WPS 私有格式无法生成，请改为 .docx",
    "et": "WPS 表格私有格式无法生成，请改为 .xlsx",
    # 影音
    "mp3": "音频需要真实声音素材，无法凭空生成",
    "wav": "音频需要真实声音素材，无法凭空生成",
    "flac": "音频需要真实声音素材，无法凭空生成",
    "aac": "音频需要真实声音素材，无法凭空生成",
    "ogg": "音频需要真实声音素材，无法凭空生成",
    "m4a": "音频需要真实声音素材，无法凭空生成",
    # 可执行与系统镜像
    "apk": "可执行安装包无法由文本生成",
    "aab": "可执行安装包无法由文本生成",
    "ipa": "可执行安装包无法由文本生成",
    "exe": "可执行程序无法由文本生成",
    "msi": "安装程序无法由文本生成",
    "dll": "二进制库无法由文本生成",
    "so": "二进制库无法由文本生成",
    "dylib": "二进制库无法由文本生成",
    "jar": "Java 归档请用 .zip 或提供源码 .java",
    "class": "编译产物无法由文本生成",
    "pyc": "编译产物无法由文本生成",
    "bin": "二进制文件无法由文本生成",
    "iso": "系统镜像无法由文本生成",
    "img": "镜像文件无法由文本生成",
    "dmg": "系统镜像无法由文本生成",
    "deb": "安装包无法由文本生成",
    "rpm": "安装包无法由文本生成",
    # 设计/工程文件
    "psd": "PSD 分层源文件无法生成，可改为 .png",
    "ai": "Illustrator 源文件无法生成，可改为 .svg 或 .png",
    "sketch": "设计源文件无法生成，可改为 .png",
    "fig": "Figma 源文件无法生成，可改为 .png",
    "xcf": "GIMP 源文件无法生成，可改为 .png",
    "blend": "Blender 工程无法生成",
    "3ds": "3D 工程无法生成",
    "obj": "3D 模型无法生成",
    "stl": "3D 模型无法生成",
    "dwg": "CAD 工程无法生成",
    "dxf": "CAD 工程无法生成",
    # 数据库与字体
    "db": "数据库文件无法生成，可改用 .sql",
    "sqlite": "数据库文件无法生成，可改用 .sql",
    "sqlite3": "数据库文件无法生成，可改用 .sql",
    "ttf": "字体文件无法生成",
    "otf": "字体文件无法生成",
    "woff": "字体文件无法生成",
    "woff2": "字体文件无法生成",
    "odt": "ODT 暂不支持，请改用 .docx",
    "ods": "ODS 暂不支持，请改用 .xlsx",
    "odp": "ODP 暂不支持，请改用 .pptx",
    "epub": "EPUB 暂不支持，可先导出 .docx 或 .pdf",
    "mobi": "MOBI 暂不支持，可先导出 .pdf",
}

ALL_TEXT_LABEL = "纯文本 / 代码 / 配置"


def normalize_ext(filename: str) -> str:
    """从文件名取小写扩展名，支持 .tar.gz 这类双扩展名。"""
    name = (filename or "").strip().lower()
    if name.endswith(".tar.gz"):
        return "tgz"
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[1]


def kind_of(ext: str) -> str:
    """返回 text / structured / image / archive / unsupported / unknown。"""
    ext = ext.lower()
    if ext in STRUCTURED:
        if ext in ARCHIVE_EXTS:
            return "archive"
        if ext in VIDEO_EXTS:
            return "video"
        if ext in IMAGE_EXTS:
            return "image"
        return "structured"
    if ext in TEXT_EXTS:
        return "text"
    if ext in UNSUPPORTED:
        return "unsupported"
    return "unknown"


def is_available(ext: str) -> bool:
    fmt = STRUCTURED.get(ext.lower())
    if fmt is None:
        return True
    return fmt.available()


def capability_report() -> str:
    """生成给 AI / 用户看的支持清单。"""
    lines = ["【可生成的文件格式】"]
    lines.append("· 文档类：" + "、".join(
        f".{e}" for e, f in STRUCTURED.items() if e in {"docx", "pdf", "pptx", "xlsx"} and f.available()
    ))
    imgs = [f".{e}" for e, f in STRUCTURED.items() if e in IMAGE_EXTS and f.available()]
    if imgs:
        lines.append("· 图片类：" + "、".join(imgs))
    arcs = [f".{e}" for e, f in STRUCTURED.items() if e in ARCHIVE_EXTS and f.available()]
    if arcs:
        lines.append("· 压缩包：" + "、".join(arcs))
    vids = [f".{e}" for e, f in STRUCTURED.items() if e in VIDEO_EXTS and f.available()]
    if vids:
        lines.append("· 视频类：" + "、".join(vids) + "（需要设备上有 ffmpeg，否则自动降级为动图）")
    lines.append("· 文本类：.txt .md .json .csv .html .xml .yaml .ini .py .js .sql .svg .srt .ics .vcf 等 150+ 种")
    missing = [f".{e}" for e, f in STRUCTURED.items() if not f.available()]
    if missing:
        lines.append(
            "（当前环境缺少依赖，暂不可用：" + "、".join(missing) + "，可让管理员安装插件依赖）"
        )
    lines.append("")
    lines.append("【不支持的格式】")
    lines.append(
        "音频(mp3/wav/flac)、可执行程序(exe/apk/dll/so)、系统镜像(iso/dmg)、"
        "设计源文件(psd/ai/sketch/dwg)、数据库(db/sqlite)、字体文件、"
        "旧版 Office(.doc/.xls/.ppt，建议改用 .docx/.xlsx/.pptx)、"
        ".avi/.mkv/.webm 容器（视频请用 .mp4）等无法由文字凭空生成。"
        "遇到这类请求应直接说明无法生成，并建议可行的替代格式。"
    )
    return "\n".join(lines)


def summary_short() -> str:
    """一行式摘要，用于工具描述。"""
    avail = [e for e, f in STRUCTURED.items() if f.available()]
    return "支持 docx/xlsx/pdf/pptx/图片/zip 及 150+ 文本类格式（当前可用：" + "、".join(
        "." + e for e in avail
    ) + "）"
