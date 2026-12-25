#!/usr/bin/env python3
"""Put your own picture into the built app, on your own laptop. usage: personalise.py <in.ipa> <picture.png> <out.ipa>   (needs Pillow)"""
import io
import re
import sys
import zipfile

from PIL import Image

src, picture, dst = sys.argv[1:]
im = Image.open(picture).convert("RGBA")
flat = Image.new("RGBA", im.size, im.getpixel((im.width // 2, im.height // 50))[:3] + (255,))  # iPhone icons have no see-through corners
flat.alpha_composite(im)
flat = flat.convert("RGB")
done = 0
with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as b:
    for i in a.infolist():
        data = a.read(i)
        m = re.fullmatch(r"Payload/Hambe\.app/(AppIcon60x60@2x|AppIcon60x60@3x|AppIcon76x76@2x~ipad|HambeIcon)\.png", i.filename)
        if m:
            n = {"AppIcon60x60@2x": 120, "AppIcon60x60@3x": 180, "AppIcon76x76@2x~ipad": 152, "HambeIcon": 360}[m[1]]
            out = io.BytesIO()
            flat.resize((n, n), Image.LANCZOS).save(out, "PNG")
            data, done = out.getvalue(), done + 1
        b.writestr(i, data)
if done != 4:
    sys.exit(f"only {done} of 4 icons were found in {src}")
