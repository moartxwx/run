"""截图感知哈希(dHash 64 位)与汉明距离。

同一张截图经微信压缩重传后字节不同,故用感知哈希去重(设计文档 4.4)。
"""

from __future__ import annotations

import io

from PIL import Image


def dhash_image(img: Image.Image) -> str:
    """对 PIL 图像计算 64 位 dHash,返回 16 位十六进制字符串。"""
    img = img.convert("L").resize((9, 8), Image.LANCZOS)
    pixels = list(img.tobytes())  # L 模式下每字节即一个像素,9*8=72 个
    bits = []
    for row in range(8):
        for col in range(8):
            bits.append(pixels[row * 9 + col] > pixels[row * 9 + col + 1])
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return f"{value:016x}"


def dhash(image_bytes: bytes) -> str:
    """计算 64 位 dHash,返回 16 位十六进制字符串。"""
    return dhash_image(Image.open(io.BytesIO(image_bytes)))


def hamming(hash_a: str, hash_b: str) -> int:
    """两个十六进制 dHash 的汉明距离(0~64)。"""
    x, y = int(hash_a, 16), int(hash_b, 16)
    return (x ^ y).bit_count()
