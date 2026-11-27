"""Generate SSD1306 16x16 Chinese bitmap font C header using Windows GDI (no Pillow required).

Usage:
    python gen_oled_cn_font.py --chars "音乐播放器播放暂停" --out oled_font_cn.h --mcu stm32
    python gen_oled_cn_font.py --text-file ui_strings.txt --out oled_font_cn.h --mcu c51
"""
from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as w
import sys
from pathlib import Path

BI_RGB = 0
DIB_RGB_COLORS = 0
OUT_DEFAULT_PRECIS = 0
CLIP_DEFAULT_PRECIS = 0
NONANTIALIASED_QUALITY = 3
DEFAULT_PITCH = 0
FF_DONTCARE = 0
GB2312_CHARSET = 134
FW_NORMAL = 400
TRANSPARENT = 1


class BITMAPINFOHEADER(ct.Structure):
    _fields_ = [
        ("biSize", w.DWORD),
        ("biWidth", w.LONG),
        ("biHeight", w.LONG),
        ("biPlanes", w.WORD),
        ("biBitCount", w.WORD),
        ("biCompression", w.DWORD),
        ("biSizeImage", w.DWORD),
        ("biXPelsPerMeter", w.LONG),
        ("biYPelsPerMeter", w.LONG),
        ("biClrUsed", w.DWORD),
        ("biClrImportant", w.DWORD),
    ]


class BITMAPINFO(ct.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", w.DWORD * 3)]


def extract_unique_cn(text: str) -> list[str]:
    """Return unique non-ASCII characters in order of first appearance."""
    seen: set[str] = set()
    out: list[str] = []
    for ch in text:
        if ord(ch) >= 0x80 and ch not in seen:
            seen.add(ch)
            out.append(ch)
    return out


def rasterize_16x16_ssd1306(chars: list[str], font_name: str = "SimSun") -> list[tuple[str, bytes]]:
    """Render each character into 16x16 monochrome pixels and pack as 32-byte SSD1306 column-major pages.

    Byte layout (standard SSD1306 page addressing, LSB on top):
      bytes[0..15]  = top 8 rows (y=0..7), col 0..15, bit y
      bytes[16..31] = bottom 8 rows (y=8..15), col 0..15, bit (y-8)
    """
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    user = ct.WinDLL("user32", use_last_error=True)

    gdi.CreateCompatibleDC.argtypes = (w.HDC,)
    gdi.CreateCompatibleDC.restype = w.HDC
    gdi.CreateDIBSection.argtypes = (w.HDC, ct.POINTER(BITMAPINFO), w.UINT, ct.POINTER(ct.c_void_p), w.HANDLE, w.DWORD)
    gdi.CreateDIBSection.restype = w.HBITMAP
    gdi.SelectObject.argtypes = (w.HDC, w.HGDIOBJ)
    gdi.SelectObject.restype = w.HGDIOBJ
    gdi.CreateFontW.argtypes = (
        ct.c_int, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
        w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD,
        w.DWORD, w.DWORD, w.DWORD, w.LPCWSTR,
    )
    gdi.CreateFontW.restype = w.HFONT
    gdi.SetBkMode.argtypes = (w.HDC, ct.c_int)
    gdi.SetTextColor.argtypes = (w.HDC, w.DWORD)
    gdi.TextOutW.argtypes = (w.HDC, ct.c_int, ct.c_int, w.LPCWSTR, ct.c_int)
    gdi.DeleteObject.argtypes = (w.HGDIOBJ,)
    gdi.DeleteDC.argtypes = (w.HDC,)
    user.GetDC.argtypes = (w.HWND,)
    user.GetDC.restype = w.HDC
    user.ReleaseDC.argtypes = (w.HWND, w.HDC)

    screen_dc = user.GetDC(None)
    mem_dc = gdi.CreateCompatibleDC(screen_dc)
    user.ReleaseDC(None, screen_dc)

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ct.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = 16
    bmi.bmiHeader.biHeight = -16  # top-down DIB
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB

    bits_ptr = ct.c_void_p()
    hbmp = gdi.CreateDIBSection(mem_dc, ct.byref(bmi), DIB_RGB_COLORS, ct.byref(bits_ptr), None, 0)
    if not hbmp:
        gdi.DeleteDC(mem_dc)
        raise ct.WinError(ct.get_last_error())

    old_bmp = gdi.SelectObject(mem_dc, hbmp)
    hfont = gdi.CreateFontW(
        -16, 0, 0, 0, FW_NORMAL, 0, 0, 0,
        GB2312_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        NONANTIALIASED_QUALITY, DEFAULT_PITCH | FF_DONTCARE, font_name,
    )
    old_font = gdi.SelectObject(mem_dc, hfont)
    gdi.SetBkMode(mem_dc, TRANSPARENT)
    gdi.SetTextColor(mem_dc, 0x00FFFFFF)

    buf_type = ct.c_uint32 * (16 * 16)
    pixels = ct.cast(bits_ptr, ct.POINTER(buf_type)).contents

    results: list[tuple[str, bytes]] = []
    try:
        for ch in chars:
            ct.memset(bits_ptr, 0, 16 * 16 * 4)
            gdi.TextOutW(mem_dc, 0, 0, ch, 1)
            data = bytearray(32)
            for col in range(16):
                top = 0
                bot = 0
                for row in range(8):
                    if (pixels[row * 16 + col] & 0xFFFFFF) != 0:
                        top |= 1 << row
                    if (pixels[(row + 8) * 16 + col] & 0xFFFFFF) != 0:
                        bot |= 1 << row
                data[col] = top
                data[16 + col] = bot
            results.append((ch, bytes(data)))
    finally:
        gdi.SelectObject(mem_dc, old_font)
        gdi.SelectObject(mem_dc, old_bmp)
        gdi.DeleteObject(hfont)
        gdi.DeleteObject(hbmp)
        gdi.DeleteDC(mem_dc)

    return results


def format_header(entries: list[tuple[str, bytes]], mcu: str, encoding: str) -> str:
    """Format C header with GBK byte keys so Keil C51 / ARMCC source literals match directly."""
    qualifier = "code const" if mcu == "c51" else "static const"
    lines = [
        "#ifndef __OLED_FONT_CN_H",
        "#define __OLED_FONT_CN_H",
        "",
        "/* Auto-generated 16x16 SSD1306 column-major font (SimSun, GBK 2-byte keys). */",
        "typedef struct {",
        "    unsigned char gbk[2];",
        "    unsigned char data[32];",
        "} OLED_CN_Glyph;",
        "",
        f"#define OLED_CN_COUNT {len(entries)}",
        "",
        f"{qualifier} OLED_CN_Glyph OLED_CN_TABLE[OLED_CN_COUNT] = {{",
    ]
    for ch, raw in entries:
        gbk = ch.encode("gbk")
        if len(gbk) != 2:
            raise ValueError(f"Character {ch!r} is not a 2-byte GBK glyph: {gbk!r}")
        row1 = ", ".join(f"0x{b:02X}" for b in raw[:16])
        row2 = ", ".join(f"0x{b:02X}" for b in raw[16:])
        comment = ch if encoding.lower() in ("utf-8", "utf8", "gbk") else f"U+{ord(ch):04X}"
        lines.append(f"    {{ {{0x{gbk[0]:02X}, 0x{gbk[1]:02X}}}, {{ /* {comment} */")
        lines.append(f"        {row1},")
        lines.append(f"        {row2}")
        lines.append("    } },")
    lines.extend([
        "};",
        "",
        "#endif",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate SSD1306 16x16 Chinese font header.")
    parser.add_argument("--chars", default="", help="Chinese characters/strings to include")
    parser.add_argument("--text-file", type=Path, help="Optional UTF-8/GBK file to extract unique Chinese characters from")
    parser.add_argument("--out", type=Path, required=True, help="Output .h file path")
    parser.add_argument("--mcu", choices=("stm32", "c51"), default="stm32", help="Target MCU memory qualifier")
    parser.add_argument("--encoding", default="gbk", help="Output header encoding (default: gbk for Keil)")
    parser.add_argument("--font", default="SimSun", help="Windows font face name (default: SimSun)")
    parser.add_argument("--preview", action="store_true", help="Print ASCII preview of first 3 glyphs")
    args = parser.parse_args()

    raw_text = args.chars
    if args.text_file:
        data = args.text_file.read_bytes()
        try:
            raw_text += data.decode("utf-8")
        except UnicodeDecodeError:
            raw_text += data.decode("gbk")

    chars = extract_unique_cn(raw_text)
    if not chars:
        print("No non-ASCII characters provided.", file=sys.stderr)
        return 2

    entries = rasterize_16x16_ssd1306(chars, font_name=args.font)
    header = format_header(entries, mcu=args.mcu, encoding=args.encoding)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(header, encoding=args.encoding)

    print(f"OK: {len(entries)} glyphs -> {args.out} ({args.mcu}, {args.encoding})")
    if args.preview:
        for ch, raw in entries[:3]:
            print(f"--- {ch} ---")
            for y in range(16):
                page = 0 if y < 8 else 16
                bit = y if y < 8 else y - 8
                line = "".join("#" if (raw[page + x] >> bit) & 1 else "." for x in range(16))
                print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
