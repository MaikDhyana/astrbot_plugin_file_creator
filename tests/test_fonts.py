"""字体探测与 PDF 降级链路的专项测试。"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from filegen import fonts  # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} :: {detail}")
        print(f"  ❌ {name}  {detail}")


def main() -> int:
    print("=== 1. 字体可用性判定 ===")
    fonts.reset_cache()
    chosen = fonts.find_cjk_font()
    check("能找到中文字体", chosen is not None, str(chosen))
    if chosen:
        ok = fonts._render_cjk(chosen[0], chosen[1])
        check("选中字体能渲染汉字", ok, str(chosen))

    print("\n=== 2. 假字体不会被误判 ===")
    fake = Path("/tmp/fake_latin.ttf")
    # 用一个只有拉丁字形的字体冒充中文
    latin = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    if latin.is_file():
        check("拉丁字体被判为不可渲染中文", not fonts._render_cjk(str(latin), 0), str(latin))
    else:
        check("拉丁字体被判为不可渲染中文（跳过，文件不存在）", True)

    print("\n=== 3. 不存在路径安全返回 ===")
    check("不存在字体不崩溃", fonts._render_cjk("/no/such/font.ttf", 0) is False)
    check("find_cjk_font 接受空路径", fonts.find_cjk_font([""]) is not None)

    print("\n=== 4. 缓存与重置 ===")
    a = fonts.find_cjk_font()
    b = fonts.find_cjk_font()
    check("结果有缓存", a == b, f"{a} vs {b}")
    fonts.reset_cache()
    c = fonts.find_cjk_font()
    check("重置后仍能探测", c is not None, str(c))

    print("\n=== 5. 自检报告 ===")
    report = fonts.diagnose()
    check("报告含 Python 版本", "Python" in report)
    check("报告含 PDF 模式", "PDF 模式" in report)
    check("报告含字体信息", "当前字体" in report)
    check("报告不太长", len(report) < 3000, str(len(report)))

    print("\n=== 5.5 内置字体兜底 ===")
    saved = (fonts.CANDIDATES, fonts.BOLD_CANDIDATES, fonts.MONO_CANDIDATES, fonts.SCAN_DIRS)
    try:
        fonts.CANDIDATES = []
        fonts.BOLD_CANDIDATES = []
        fonts.MONO_CANDIDATES = []
        fonts.SCAN_DIRS = []
        fonts.reset_cache()
        bundled = fonts.find_cjk_font()
        check("无系统字体时用内置字体", bundled is not None and "cjk-fallback" in str(bundled), str(bundled))
        if bundled:
            check(
                "内置字体能渲染汉字",
                fonts._render_cjk(bundled[0], bundled[1]),
                str(bundled),
            )
    finally:
        fonts.CANDIDATES, fonts.BOLD_CANDIDATES, fonts.MONO_CANDIDATES, fonts.SCAN_DIRS = saved
        fonts.reset_cache()

    print("\n=== 5.6 Pillow 不支持 ttc 时回退内置 TTF ===")
    from PIL import ImageFont as _IF

    _orig = _IF.truetype

    def _strict(font=None, size=10, index=0, **kw):
        if isinstance(font, str) and font.lower().endswith((".ttc", ".otc")):
            raise OSError("cannot handle TTC file")
        return _orig(font, size, index=index, **kw)

    _IF.truetype = _strict
    try:
        fonts.reset_cache()
        picked = fonts.find_cjk_font()
        check(
            "ttc 不可用时选中内置 TTF",
            picked is not None and "cjk-fallback" in str(picked),
            str(picked),
        )
        if picked:
            check("内置 TTF 在该环境下可渲染", fonts._render_cjk(picked[0], picked[1]), str(picked))
    finally:
        _IF.truetype = _orig
        fonts.reset_cache()

    print("\n=== 6. PDF 三级兜底 ===")
    import filegen.pdfgen as pg

    check("can_embed_cjk 返回布尔", isinstance(pg.can_embed_cjk(), bool))
    check("CID 字体可注册", _cid_ok())

    print("\n" + "=" * 50)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("\n失败明细：")
        for f in FAILURES:
            print("  -", f)
    return 0 if FAIL == 0 else 1


def _cid_ok() -> bool:
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont

        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        return True
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
