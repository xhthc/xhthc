"""Self-contained square portraits for the profile card."""

import base64
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.request import Request, urlopen

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[1]
MODES = ('none', 'framed-avatar', 'dither-1bit', 'monogram')


def load_image(data):
    with Image.open(BytesIO(data), formats=('PNG', 'JPEG', 'WEBP')) as image:
        return ImageOps.exif_transpose(image).convert('RGB')


def load(config, *, cache_only=False):
    if config['source'] == 'local':
        for ext in ('png', 'jpg', 'jpeg', 'webp'):
            path = ROOT / f'avatar.{ext}'
            if path.is_file():
                return load_image(path.read_bytes())
        if cache_only:
            return None
        raise FileNotFoundError('Local source requires avatar.png, .jpg, .jpeg or .webp')
    url = config[config['source']]
    if not url.startswith('https://'):
        raise ValueError('Avatar URLs must use HTTPS')
    cache = ROOT / '.cache' / 'avatars' / sha256(url.encode()).hexdigest()[:16]
    if cache_only:
        return load_image(cache.read_bytes()) if cache.is_file() else None
    try:
        with urlopen(Request(url, headers={'User-Agent': 'profile-readme'}), timeout=20) as response:
            data = response.read(10_000_001)
        if len(data) > 10_000_000:
            raise ValueError('Avatar exceeds 10 MB')
        image = load_image(data)
    except (OSError, ValueError) as error:
        if not cache.is_file():
            raise
        print(f'Avatar download failed ({error}); using cached image.', file=sys.stderr)
        return load_image(cache.read_bytes())
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    return image


def atkinson(gray):
    width, height = gray.size
    samples = list(gray.tobytes())
    pixels = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            i = y * width + x
            pixels[i] = int(samples[i] >= 128)
            error = (samples[i] - 255 * pixels[i]) / 8
            # Atkinson deliberately propagates only six eighths of each error.
            for dx, dy in ((1, 0), (2, 0), (-1, 1), (0, 1), (1, 1), (0, 2)):
                if 0 <= x + dx < width and y + dy < height:
                    samples[i + dx + dy * width] += error
    return Image.frombytes('P', gray.size, bytes(pixels))


def raster(image, mode, colors):
    # Keep the eyes and flower in frame when using a tall original.
    crop = ImageOps.fit(image, (320, 320), Image.Resampling.LANCZOS, centering=(.5, .08))
    if mode == 'framed-avatar':
        crop = ImageEnhance.Contrast(crop).enhance(1.035)
        for quality in (92, 87, 80, 68, 55):
            buffer = BytesIO()
            crop.save(buffer, 'JPEG', quality=quality, optimize=True, subsampling=0 if quality >= 87 else 2)
            if buffer.tell() <= 45_000:
                break
        mime = 'jpeg'
    elif mode == 'dither-1bit':
        gray = crop.convert('L').resize((128, 128), Image.Resampling.LANCZOS)
        # Keep the lashes dark and the catchlights bright before quantization.
        gray = gray.point(lambda v: 255 * (v / 255) ** 1.25)
        gray = ImageEnhance.Contrast(gray).enhance(1.20)
        bits = atkinson(gray.filter(ImageFilter.UnsharpMask(radius=2, percent=250, threshold=2)))
        palette = (colors['base'], colors['text']) if colors['dark'] else (colors['text'], colors['base'])
        bits.putpalette(bytes.fromhex(''.join(color[1:] for color in palette)))
        buffer = BytesIO()
        bits.save(buffer, 'PNG', bits=1, optimize=True)
        mime = 'png'
    else:
        raise ValueError(f'Unsupported raster mode: {mode}')
    return f'data:image/{mime};base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
