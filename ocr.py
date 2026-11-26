"""图片文字识别：优先 RapidOCR（PP-OCR 模型，中英混排准确），退回 Windows 自带 OCR。

两个引擎都是可选依赖：都没装时 available() 返回 False，界面给出安装提示而不是崩溃。
"""
import importlib.util
import io
import re

from PIL import Image

# 汉字（含扩展 A、兼容区）与全角标点，用于去掉识别结果里汉字之间多余的空格。
_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_PUNCT = "，。、；：！？（）【】《》“”‘’—…·"
_MAX_SIDE = 2200  # 超过这个尺寸的截图先缩小，识别速度与精度都更稳。
_MIN_SIDE = 24


class OcrUnavailable(RuntimeError):
    """没有可用的识别引擎。"""


def _has(module):
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def engine_name():
    """返回将使用的引擎名称，没有引擎时返回空字符串。"""
    if _has("rapidocr_onnxruntime"):
        return "RapidOCR"
    if _has("winsdk") or _has("winrt"):
        return "Windows OCR"
    return ""


def available():
    return bool(engine_name())


def normalize_text(text):
    """规整识别结果：统一换行、压缩空格、去掉汉字之间被切开的空格。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\u3000\u00a0]+", " ", line).strip()
        line = re.sub(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])", "", line)
        for punct in _CJK_PUNCT:
            line = line.replace(f" {punct}", punct).replace(f"{punct} ", punct)
        line = re.sub(r"(?<=[（【《“‘])\s+", "", line)
        lines.append(line)
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _join_pieces(pieces):
    """把同一行里被切成几段的文字接回去：汉字之间不加空格，英文之间保留空格。"""
    out = ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if not out:
            out = piece
            continue
        left, right = out[-1], piece[0]
        if re.match(rf"[{_CJK}，。、；：！？（）【】《》“”‘’]", left) or \
                re.match(rf"[{_CJK}，。、；：！？（）【】《》“”‘’]", right):
            out += piece
        else:
            out += " " + piece
    return out


def _order_rows(rows):
    """按从上到下、从左到右的顺序把散块拼成文本行。"""
    items = []
    for row in rows:
        try:
            box, text = row[0], row[1]
        except (TypeError, IndexError):
            continue
        if not text:
            continue
        try:
            ys = [point[1] for point in box]
            xs = [point[0] for point in box]
        except (TypeError, IndexError):
            items.append((0.0, 0.0, text, 12.0))
            continue
        items.append((min(ys), min(xs), text, max(ys) - min(ys)))
    items.sort(key=lambda item: (item[0], item[1]))

    lines = []  # [top, [pieces], bottom]
    for top, _left, text, height in items:
        if lines:
            last = lines[-1]
            line_height = max(8.0, min(height, last[2] - last[0]) or height)
            if abs(top - last[0]) <= line_height * 0.6:
                last[1].append(text)
                last[2] = max(last[2], top + height)
                continue
        lines.append([top, [text], top + height])
    return [_join_pieces(line[1]) for line in lines]


def _prepare(image):
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    elif image.mode == "L":
        image = image.convert("RGB")
    width, height = image.size
    if min(width, height) < _MIN_SIDE:
        return None
    scale = min(1.0, _MAX_SIDE / max(width, height))
    if scale < 1.0:
        image = image.resize((max(1, int(width * scale)), max(1, int(height * scale))),
                             Image.LANCZOS)
    return image


_rapid_engine = None
_rapid_broken = False


def _rapid_recognize(image):
    global _rapid_engine, _rapid_broken
    if _rapid_broken:
        raise OcrUnavailable("RapidOCR 初始化失败")
    try:
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as error:
        _rapid_broken = True
        raise OcrUnavailable(str(error)) from error
    if _rapid_engine is None:
        try:
            _rapid_engine = RapidOCR()
        except Exception as error:  # 模型文件缺失等
            _rapid_broken = True
            raise OcrUnavailable(str(error)) from error
    array = np.asarray(image)[:, :, ::-1]  # RGB -> BGR
    result, _elapse = _rapid_engine(array)
    if not result:
        return ""
    lines = _order_rows(result)
    return normalize_text("\n".join(lines))


def _windows_recognize(image):
    try:
        import asyncio

        from winsdk.windows.globalization import Language
        from winsdk.windows.graphics.imaging import (
            BitmapAlphaMode, BitmapDecoder, BitmapPixelFormat,
        )
        from winsdk.windows.media.ocr import OcrEngine
        from winsdk.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except ImportError as error:
        raise OcrUnavailable(str(error)) from error

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        for tag in ("zh-Hans-CN", "zh-CN", "en-US"):
            engine = OcrEngine.try_create_from_language(Language(tag))
            if engine is not None:
                break
    if engine is None:
        raise OcrUnavailable("系统没有安装可用的 OCR 语言包")

    async def run():
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(buffer.getvalue())
        await writer.store_async()
        await writer.flush_async()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async(
            BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED)
        return await engine.recognize_async(bitmap)

    result = asyncio.run(run())
    return normalize_text("\n".join(line.text for line in result.lines))


def recognize(image):
    """识别 PIL 图片中的文字，返回规整后的多行文本。"""
    prepared = _prepare(image)
    if prepared is None:
        return ""
    name = engine_name()
    if name == "RapidOCR":
        return _rapid_recognize(prepared)
    if name == "Windows OCR":
        return _windows_recognize(prepared)
    raise OcrUnavailable("未安装图片识别组件")
