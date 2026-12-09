"""dHash 感知哈希与汉明距离。"""

import io

from PIL import Image

from run_bot.core.imagehash import dhash, hamming
from tests.conftest import make_image


def test_same_bytes_same_hash():
    img = make_image(seed=1)
    assert dhash(img) == dhash(img)


def test_jpeg_recompression_is_close():
    """同一张图经 JPEG 压缩(模拟微信重传)后汉明距离应很小。"""
    png = make_image(seed=2)
    img = Image.open(io.BytesIO(png)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=60)
    jpeg = buf.getvalue()
    assert hamming(dhash(png), dhash(jpeg)) <= 5


def test_different_images_far_apart():
    a, b = make_image(seed=3), make_image(seed=4)
    assert hamming(dhash(a), dhash(b)) > 5
