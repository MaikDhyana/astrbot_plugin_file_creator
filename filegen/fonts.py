"""跨平台中文字体探测。

核心改进：不只看文件是否存在，而是**真的渲染一次汉字**来判断字体是否可用。
判定方式是比较「中」和「国」两个字的像素：缺字形时两者都是同一个方框，
像素完全一致；真字形则必然不同。这样可以避开「加载成功但显示方块」的坑。

探测顺序：
1. 内置的已知路径（Android / Linux / macOS / Windows）
2. 配置里指定的 font_path
3. 扫描常见字体目录，按文件名关键词找 CJK 字体
4. 扫描目录里全部字体，逐个试（有限数量）

结果全部进程内缓存，不会每次生成都重新扫盘。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

# (路径, ttc 子字体索引, 描述)
CANDIDATES: list[tuple[str, int, str]] = [
    # Android
    ("/system/fonts/NotoSansCJK-Regular.ttc", 2, "Noto Sans CJK SC"),
    ("/system/fonts/NotoSansCJK-Regular.ttc", 0, "Noto Sans CJK"),
    ("/system/fonts/NotoSerifCJK-Regular.ttc", 2, "Noto Serif CJK SC"),
    ("/system/fonts/NotoSansSC-Regular.otf", 0, "Noto Sans SC"),
    ("/system/fonts/DroidSansFallback.ttf", 0, "Droid Sans Fallback"),
    ("/system/fonts/DroidSansChinese.ttf", 0, "Droid Sans Chinese"),
    ("/system/fonts/DroidSansFallbackFull.ttf", 0, "Droid Sans Fallback Full"),
    # 小米 / 欧版
    ("/product/fonts/MiSansVF.ttf", 0, "MiSans"),
    ("/product/fonts/MiSans-Regular.ttf", 0, "MiSans Regular"),
    ("/system_ext/fonts/MiSansTCVF.ttf", 0, "MiSans TC"),
    ("/system_ext/fonts/MiSansJapaneseVF.ttf", 0, "MiSans JP"),
    # Linux
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0, "WenQuanYi Micro Hei"),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0, "WenQuanYi Zen Hei"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2, "Noto Sans CJK SC"),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2, "Noto Sans CJK SC"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf", 0, "Noto Sans CJK SC"),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2, "Noto Sans CJK SC"),
    ("/usr/share/fonts/truetype/arphic/uming.ttc", 0, "AR PL UMing"),
    ("/usr/share/fonts/truetype/arphic/ukai.ttc", 0, "AR PL UKai"),
    # macOS
    ("/System/Library/Fonts/PingFang.ttc", 0, "PingFang SC"),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0, "Heiti SC"),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0, "Hiragino Sans GB"),
    ("/Library/Fonts/Arial Unicode.ttf", 0, "Arial Unicode MS"),
    # Windows
    ("C:/Windows/Fonts/msyh.ttc", 0, "Microsoft YaHei"),
    ("C:/Windows/Fonts/msyh.ttf", 0, "Microsoft YaHei"),
    ("C:/Windows/Fonts/simhei.ttf", 0, "SimHei"),
    ("C:/Windows/Fonts/simsun.ttc", 0, "SimSun"),
    ("C:/Windows/Fonts/Deng.ttf", 0, "DengXian"),
    # Termux
    ("/data/data/com.termux/files/usr/share/fonts/wqy-microhei.ttc", 0, "WQY Micro Hei"),
    ("/data/data/com.termux/files/usr/share/fonts/TTF/droid_sans_fallback.ttf", 0, "Droid Fallback"),
]

# 粗体：只放真含汉字的粗体，绝不退回拉丁粗体
BOLD_CANDIDATES: list[tuple[str, int, str]] = [
    ("/system/fonts/NotoSansCJK-Bold.ttc", 2, "Noto Sans CJK SC Bold"),
    ("/system/fonts/NotoSerifCJK-Bold.ttc", 2, "Noto Serif CJK SC Bold"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2, "Noto Sans CJK SC Bold"),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 2, "Noto Sans CJK SC Bold"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf", 0, "Noto Sans CJK SC Bold"),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2, "Noto Sans CJK SC Bold"),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 1, "WenQuanYi Zen Hei"),
    ("/System/Library/Fonts/PingFang.ttc", 1, "PingFang SC Semibold"),
    ("C:/Windows/Fonts/msyhbd.ttc", 0, "Microsoft YaHei Bold"),
]

MONO_CANDIDATES: list[tuple[str, int, str]] = [
    ("/system/fonts/DroidSansMono.ttf", 0, "Droid Sans Mono"),
    ("/system/fonts/RobotoMono-Regular.ttf", 0, "Roboto Mono"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0, "DejaVu Sans Mono"),
    ("C:/Windows/Fonts/consola.ttf", 0, "Consolas"),
    ("/System/Library/Fonts/Menlo.ttc", 0, "Menlo"),
]

# 内置兜底字体（子集化的文泉驿微米黑，见 assets/LICENSE-wqy.txt）
_ASSET_DIR = Path(__file__).resolve().parent / "assets"
BUNDLED_FONT = str(_ASSET_DIR / "cjk-fallback.ttf")

# 扫描目录（按优先级）
SCAN_DIRS = [
    "/system/fonts",
    "/product/fonts",
    "/system_ext/fonts",
    "/data/system/fonts",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "/Library/Fonts",
    "/System/Library/Fonts",
    "C:/Windows/Fonts",
    str(Path.home() / ".fonts"),
    str(Path.home() / ".local/share/fonts"),
]

# 文件名关键词（判断是否值得进一步验证）
_CJK_HINTS = (
    "cjk", "sc", "cn", "chinese", "han", "hei", "song", "kai", "ming", "yahei",
    "simsun", "simhei", "misans", "wqy", "droid", "fangsong", "notosans", "notoserif",
    "sourcehan", "source", "pingfang", "hiragino", "deng", "kai", "uming", "ukai",
)

FONT_EXTS = (".ttf", ".ttc", ".otf", ".otc")

_cached_cjk: tuple[str, int, str] | None | bool = False
_cached_bold: tuple[str, int, str] | None | bool = False
_cached_mono: tuple[str, int, str] | None | bool = False
_probe_cache: dict[tuple[str, int], bool] = {}
_scan_cache: list[tuple[str, int, str]] | None = None
_logged: set[str] = set()
_scan_lock = threading.Lock()
_probe_lock = threading.Lock()


def _render_cjk(path: str, index: int) -> bool:
    """真正渲染两个不同的汉字，判断字体是否含中文字形。"""
    key = (path, index)
    if key in _probe_cache:
        return _probe_cache[key]
    ok = False
    try:
        from PIL import Image, ImageDraw, ImageFont

        font = None
        if index:
            try:
                font = ImageFont.truetype(path, 32, index=index)
            except Exception:
                font = None
        if font is None:
            try:
                font = ImageFont.truetype(path, 32)
            except Exception:
                font = None
        if font is not None:

            def render(ch: str) -> bytes:
                img = Image.new("L", (48, 48), 0)
                ImageDraw.Draw(img).text((2, 2), ch, font=font, fill=255)
                return img.tobytes()

            a = render("中")
            b = render("国")
            # 缺字形时两者是同一个方框，像素完全一致
            ok = bool(any(a)) and a != b
    except Exception:
        ok = False
    with _probe_lock:
        _probe_cache[key] = ok
    return ok


def _info(msg: str) -> None:
    if msg not in _logged:
        _logged.add(msg)
        logger.info("[字体] %s", msg)


def _scan_font_dirs() -> list[tuple[str, int, str]]:
    """扫描字体目录，返回通过汉字渲染校验的字体列表。"""
    global _scan_cache
    if _scan_cache is not None:
        return _scan_cache
    with _scan_lock:
        if _scan_cache is not None:  # 双检，避免并发重复扫盘
            return _scan_cache
        return _do_scan()


def _do_scan() -> list[tuple[str, int, str]]:
    global _scan_cache

    found: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    preferred: list[Path] = []
    others: list[Path] = []

    for root in SCAN_DIRS:
        try:
            if not os.path.isdir(root):
                continue
            for name in sorted(os.listdir(root)):
                if not name.lower().endswith(FONT_EXTS):
                    continue
                path = os.path.join(root, name)
                if path in seen or not os.path.isfile(path):
                    continue
                seen.add(path)
                lowered = name.lower()
                if any(h in lowered for h in _CJK_HINTS):
                    preferred.append(Path(path))
                else:
                    others.append(Path(path))
        except OSError:
            continue

    # 先试文件名像 CJK 的，再兜底试剩下的（最多 40 个）
    for candidate_list in (preferred, others[:40]):
        for path in candidate_list:
            indices = [0, 2, 1, 3, 4, 5, 6, 7] if path.suffix.lower() in (".ttc", ".otc") else [0]
            for idx in indices:
                if not path.is_file():
                    continue
                if _render_cjk(str(path), idx):
                    found.append((str(path), idx, path.stem))
                    break
    _scan_cache = found
    if found:
        _info("扫描到可用中文字体：" + "、".join(p for p, _, _ in found[:5]))
    return found


def _first_usable(
    cands: list[tuple[str, int, str]],
    extra_paths: list[str] | None = None,
    allow_bundled: bool = True,
):
    for path in extra_paths or []:
        if not path:
            continue
        try:
            if not Path(path).is_file():
                continue
        except OSError:
            continue
        for idx in (0, 2, 1):
            if _render_cjk(path, idx):
                _info(f"使用配置指定的字体：{path}")
                return (path, idx, Path(path).stem)
        logger.warning("[字体] 配置的字体无法渲染中文：%s", path)

    for path, idx, name in cands:
        try:
            if not Path(path).is_file():
                continue
        except OSError:
            continue
        if _render_cjk(path, idx):
            return (path, idx, name)
    # 系统字体都不行时用内置字体兜底（粗体查找不走这条路，改用主字体描边模拟）
    if allow_bundled and Path(BUNDLED_FONT).is_file() and _render_cjk(BUNDLED_FONT, 0):
        _info("使用内置兜底字体")
        return (BUNDLED_FONT, 0, "内置文泉驿微米黑")
    for path, idx, name in _scan_font_dirs():
        return (path, idx, name)  # noqa: B007
    return None


def find_cjk_font(extra_paths: list[str] | None = None) -> tuple[str, int, str] | None:
    """返回 (字体路径, ttc 索引, 名称)，找不到返回 None。"""
    global _cached_cjk
    if _cached_cjk is not False and not extra_paths:
        return _cached_cjk  # type: ignore[return-value]
    found = _first_usable(CANDIDATES, extra_paths)
    if not extra_paths:
        _cached_cjk = found
        if found:
            _info(f"中文字体：{found[2]}（{found[0]}[{found[1]}]）")
        else:
            logger.warning("[字体] 未找到能渲染中文的字体，PDF/图片中文将不可用")
    return found


_BOLD_HINTS = ("bold", "black", "heavy", "semibold", "demibold")


def find_bold_font(extra_paths: list[str] | None = None) -> tuple[str, int, str] | None:
    """返回真正的中文字体粗体，找不到返回 None（调用方用描边模拟加粗）。"""
    global _cached_bold
    if _cached_bold is not False and not extra_paths:
        return _cached_bold  # type: ignore[return-value]
    found = _first_usable(BOLD_CANDIDATES, extra_paths, allow_bundled=False)
    if found is not None and not any(h in Path(found[0]).name.lower() for h in _BOLD_HINTS):
        found = None  # 拿到的是常规字重，交给调用方描边模拟
    if not extra_paths:
        _cached_bold = found
    return found


def find_mono_font(extra_paths: list[str] | None = None) -> tuple[str, int, str] | None:
    global _cached_mono
    if _cached_mono is not False and not extra_paths:
        return _cached_mono  # type: ignore[return-value]
    found = None
    for path, idx, name in MONO_CANDIDATES:
        try:
            if Path(path).is_file():
                found = (path, idx, name)
                break
        except OSError:
            continue
    if found is None:
        found = find_cjk_font(extra_paths)
    if not extra_paths:
        _cached_mono = found
    return found


def reset_cache() -> None:
    """配置变更或自检时清空缓存。"""
    global _cached_cjk, _cached_bold, _cached_mono, _scan_cache, _logged
    _cached_cjk = False
    _cached_bold = False
    _cached_mono = False
    _scan_cache = None
    _probe_cache.clear()
    _logged.clear()


# ---------------------------------------------------------------- PDF 矢量字体


def _font_has_cmap_cjk(tt_font) -> bool:
    try:
        cmap = tt_font.face.charToGlyph
    except Exception:
        return False
    try:
        return all(ord(ch) in cmap for ch in "中文测试报告")
    except Exception:
        return False


def find_pdf_usable_font(extra_paths: list[str] | None = None) -> tuple[str, int, str] | None:
    """找 reportlab 能嵌入且真的含汉字字形的字体（仅 TrueType 轮廓可用）。"""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError:
        return None

    pool: list[tuple[str, int, str]] = []
    for path in extra_paths or []:
        if path:
            pool.append((path, 0, Path(path).stem))
    pool.extend(CANDIDATES)
    pool.extend(BOLD_CANDIDATES)
    pool.extend(_scan_font_dirs())
    pool.append((BUNDLED_FONT, 0, "内置文泉驿微米黑"))

    seen: set[str] = set()
    for path, idx, name in pool:
        key = f"{path}#{idx}"
        if key in seen:
            continue
        seen.add(key)
        try:
            if not Path(path).is_file():
                continue
        except OSError:
            continue
        try:
            probe = TTFont(f"probe{abs(hash(key)) % 100000}", path, subfontIndex=idx)
            pdfmetrics.registerFont(probe)
        except Exception:
            continue
        if _font_has_cmap_cjk(probe):
            return (path, idx, name)
    return None


# ---------------------------------------------------------------- 自检


def diagnose(font_path_override: str = "", pdf_vector: bool = False) -> str:
    """生成字体与依赖的诊断报告，供 /文件自检 命令输出。"""
    import platform

    lines: list[str] = []
    lines.append(f"Python {platform.python_version()} / {platform.machine()}")

    # Pillow
    try:
        import PIL

        lines.append(f"Pillow {PIL.__version__}")
    except Exception:
        lines.append("Pillow 未安装（图片、PDF 全部不可用）")

    # 其他依赖
    deps = []
    for mod, label in (("reportlab", "reportlab"), ("pptx", "python-pptx"), ("openpyxl", "openpyxl"), ("docx", "python-docx")):
        try:
            __import__(mod)
            deps.append(f"{label}✓")
        except Exception:
            deps.append(f"{label}✗")
    lines.append("依赖：" + " ".join(deps))

    reset_cache()

    # 逐个候选检测
    lines.append("")
    lines.append("内置候选：")
    checked = 0
    for path, idx, name in CANDIDATES:
        try:
            exists = Path(path).is_file()
        except OSError:
            exists = False
        if not exists:
            continue
        checked += 1
        ok = _render_cjk(path, idx)
        lines.append(f"  {'✓' if ok else '✗'} {Path(path).name}[{idx}] {name}")
        if checked >= 12:
            break
    if checked == 0:
        lines.append("  （内置路径都不存在）")

    # 扫描目录
    scanned = _scan_font_dirs()
    lines.append("")
    lines.append(f"目录扫描：找到 {len(scanned)} 个可用字体")
    for path, idx, _name in scanned[:6]:
        lines.append(f"  ✓ {path}[{idx}]")

    try:
        bundled_ok = Path(BUNDLED_FONT).is_file() and _render_cjk(BUNDLED_FONT, 0)
    except OSError:
        bundled_ok = False
    lines.append("")
    lines.append(f"内置兜底字体：{'✓ 可用' if bundled_ok else '✗ 缺失或不可用'}")

    chosen = find_cjk_font([font_path_override] if font_path_override else None)
    lines.append("")
    if chosen:
        lines.append(f"当前字体：{chosen[2]}")
        lines.append(f"  {chosen[0]}[{chosen[1]}]")
    else:
        lines.append("当前字体：无 ✗（PDF/图片中文会异常）")

    # 实际渲染验证
    if chosen:
        try:
            from PIL import Image, ImageDraw, ImageFont

            font = ImageFont.truetype(chosen[0], 32, index=chosen[1])
            img = Image.new("L", (48, 48), 0)
            ImageDraw.Draw(img).text((2, 2), "中", font=font, fill=255)
            has_pixel = bool(any(img.tobytes()))
            lines.append(f"渲染测试：{'通过' if has_pixel else '失败'}")
        except Exception as exc:
            lines.append(f"渲染测试：异常 {type(exc).__name__}: {exc}")

    # PDF 路径
    lines.append("")
    if pdf_vector:
        vec = find_pdf_usable_font([font_path_override] if font_path_override else None)
        if vec:
            lines.append(f"PDF 模式：矢量（{vec[2]}），文字可复制")
        else:
            lines.append("PDF 模式：矢量已开启但无可嵌入中文字体 → 自动退回图片渲染")
    else:
        lines.append("PDF 模式：图片渲染（中文稳定，推荐）")

    return "\n".join(lines)


def platform_note() -> str:
    font = find_cjk_font()
    if font:
        return f"使用字体：{font[2]}（{font[0]}[{font[1]}]）"
    return "未找到可用的中文字体"


def brief(font_path_override: str = "", pdf_vector: bool = False) -> str:
    """精简版自检结论，方便手机上一屏截图。"""
    import platform

    lines = []
    try:
        import PIL

        pillow_ver = f"Pillow {PIL.__version__}"
    except Exception:
        pillow_ver = "Pillow 未安装 ✗"

    deps = []
    for mod, label in (("reportlab", "reportlab"), ("pptx", "pptx")):
        try:
            __import__(mod)
            deps.append(f"{label}✓")
        except Exception:
            deps.append(f"{label}✗")

    lines.append(f"{platform.python_version()} | {pillow_ver} | {' '.join(deps)}")

    reset_cache()
    chosen = find_cjk_font([font_path_override] if font_path_override else None)
    if chosen:
        kind = "内置兜底" if "cjk-fallback" in str(chosen[0]) else "系统"
        lines.append(f"字体：{chosen[2]}（{kind}）")
        try:
            from PIL import Image, ImageDraw, ImageFont

            f = ImageFont.truetype(chosen[0], 32, index=chosen[1])
            im = Image.new("L", (48, 48), 0)
            ImageDraw.Draw(im).text((2, 2), "中", font=f, fill=255)
            lines.append("渲染测试：通过 ✓" if any(im.tobytes()) else "渲染测试：失败 ✗")
        except Exception as exc:
            lines.append(f"渲染测试：异常 ✗ {type(exc).__name__}")
    else:
        lines.append("字体：无 ✗（PDF/图片中文会异常）")

    if pdf_vector:
        lines.append("PDF：矢量模式" + ("（有可用字体）" if find_pdf_usable_font() else "（无字体，自动降级图片）"))
    else:
        lines.append("PDF：图片渲染（推荐）")

    return "\n".join(lines)
