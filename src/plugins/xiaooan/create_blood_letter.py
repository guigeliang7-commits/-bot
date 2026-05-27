"""Generate a yandere confession letter with blood-writing effects.

Creates each line as a PNG image with:
  - Blood-red text on black background
  - Blood drips falling from characters
  - Glow/bloom around text
  - Noise/texture for distressed look
Then embeds all images into a Word document.
"""
import os
import random
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops
from docx import Document
from docx.shared import Pt, Cm, Inches, RGBColor, Emu
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from lxml import etree

OUT_DIR = Path(r'c:\Users\ROG\mybot\src\plugins\xiaooan\blood_images')
OUT_DIR.mkdir(exist_ok=True)

# ── Font setup ──
FONT_DIR = Path(r'C:/Windows/Fonts')
KAI_FONT = str(FONT_DIR / 'simkai.ttf')
HEI_FONT = str(FONT_DIR / 'simhei.ttf')
FANG_FONT = str(FONT_DIR / 'simfang.ttf')
IMPACT_FONT = str(FONT_DIR / 'impact.ttf')

BLOOD_COLOR = (180, 0, 0)       # deep blood red
BLOOD_BRIGHT = (220, 20, 20)    # brighter for glow
BLOOD_DARK = (40, 0, 0)         # very dark red
BG_COLOR = (0, 0, 0)            # black


def draw_blood_drips(draw, img_w, img_h, text_bbox, count=12):
    """Draw blood drips falling from the bottom of the text area."""
    left, top, right, bottom = text_bbox
    text_w = right - left
    text_h = bottom - top

    for _ in range(count):
        # Start from the bottom of the text area
        start_x = random.randint(left + 5, right - 5)
        start_y = random.randint(bottom - 5, bottom + 10)

        # Drip length varies
        drip_len = random.randint(15, max(30, img_h - bottom))
        # Multiple segments for a natural drip
        segments = random.randint(1, 3)

        current_y = start_y
        current_x = start_x
        for seg in range(segments):
            seg_len = drip_len // segments + random.randint(-5, 10)
            end_y = min(current_y + seg_len, img_h - 2)
            end_x = current_x + random.randint(-5, 5)

            # Vary drip thickness
            width = max(1, random.randint(1, 3))
            for w in range(width):
                offset_x = w - width // 2
                draw.line(
                    [(current_x + offset_x, current_y),
                     (end_x + offset_x, end_y)],
                    fill=BLOOD_COLOR, width=1
                )

            # Blood droplet at the end
            if seg == segments - 1 and end_y < img_h - 5:
                drop_r = random.randint(2, 5)
                draw.ellipse(
                    [(end_x - drop_r, end_y - drop_r),
                     (end_x + drop_r, end_y + drop_r)],
                    fill=BLOOD_COLOR
                )

            current_y = end_y
            current_x = end_x


def draw_blood_splatter(draw, img_w, img_h, text_bbox, count=30):
    """Small blood splatter dots around text."""
    for _ in range(count):
        x = random.randint(0, img_w)
        y = random.randint(0, img_h)
        size = random.randint(1, 3)
        alpha = random.randint(80, 200)
        color = (min(255, BLOOD_COLOR[0] + random.randint(-20, 30)),
                 min(255, random.randint(0, 40)),
                 min(255, random.randint(0, 20)))
        draw.ellipse([(x, y), (x + size, y + size)], fill=color)


def add_noise(img, intensity=15):
    """Add random noise for a distressed, organic texture."""
    pixels = img.load()
    w, h = img.size
    for y in range(h):
        for x in range(w):
            r, g, b = pixels[x, y]
            if r > 5 or g > 5 or b > 5:  # only noise non-black pixels
                noise = random.randint(-intensity, intensity)
                pixels[x, y] = (
                    max(0, min(255, r + noise)),
                    max(0, min(255, g + noise // 2)),
                    max(0, min(255, b + noise // 2)),
                )


def create_text_image(line, font_size_pt, base_width=1200):
    """Create a single line of blood-writing text image."""
    font = ImageFont.truetype(KAI_FONT, font_size_pt)

    # Measure text
    temp_img = Image.new('RGBA', (1, 1))
    temp_draw = ImageDraw.Draw(temp_img)
    text_bbox = temp_draw.textbbox((0, 0), line, font=font)
    text_w = text_bbox[2] - text_bbox[0]
    text_h = text_bbox[3] - text_bbox[1]

    # Image canvas: extra space for drips
    padding_x = 60
    padding_top = 30
    padding_bottom = max(60, int(text_h * 0.6))  # room for drips
    img_w = max(text_w + padding_x * 2, base_width)
    img_h = text_h + padding_top + padding_bottom

    img = Image.new('RGBA', (img_w, img_h), BG_COLOR + (255,))
    draw = ImageDraw.Draw(img)

    # Text position (centered horizontally)
    text_x = (img_w - text_w) // 2 - text_bbox[0]
    text_y = padding_top - text_bbox[1]

    # ── Layer 1: Large soft glow (outer glow) ──
    glow_img = Image.new('RGBA', (img_w, img_h), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow_img)
    for ox in range(-6, 7, 2):
        for oy in range(-6, 7, 2):
            if ox == 0 and oy == 0:
                continue
            dist = math.sqrt(ox * ox + oy * oy)
            alpha = max(0, int(80 - dist * 12))
            if alpha > 0:
                glow_draw.text(
                    (text_x + ox, text_y + oy), line,
                    font=font, fill=(180, 0, 0, alpha)
                )
    glow_img = glow_img.filter(ImageFilter.GaussianBlur(radius=6))
    img = Image.alpha_composite(img, glow_img)

    # ── Layer 2: Medium glow ──
    mid_glow = Image.new('RGBA', (img_w, img_h), (0, 0, 0, 0))
    mid_draw = ImageDraw.Draw(mid_glow)
    for ox in range(-3, 4, 1):
        for oy in range(-3, 4, 1):
            if ox == 0 and oy == 0:
                continue
            dist = math.sqrt(ox * ox + oy * oy)
            alpha = max(0, int(120 - dist * 30))
            if alpha > 0:
                mid_draw.text(
                    (text_x + ox, text_y + oy), line,
                    font=font, fill=(200, 10, 10, alpha)
                )
    mid_glow = mid_glow.filter(ImageFilter.GaussianBlur(radius=3))
    img = Image.alpha_composite(img, mid_glow)

    # ── Layer 3: Main text in blood red ──
    draw = ImageDraw.Draw(img)
    draw.text((text_x, text_y), line, font=font, fill=BLOOD_COLOR + (255,))

    # ── Layer 4: Highlights (brighter red core) ──
    draw.text((text_x + 1, text_y), line, font=font, fill=BLOOD_BRIGHT + (60,))

    # ── Post-processing ──
    # Get actual text bounding box for drip placement
    actual_bbox = draw.textbbox((text_x, text_y), line, font=font)

    # Blood drips
    draw_blood_drips(draw, img_w, img_h, actual_bbox, count=random.randint(8, 18))

    # Blood splatter
    draw_blood_splatter(draw, img_w, img_h, actual_bbox, count=random.randint(15, 40))

    # Convert to RGB for noise processing
    img_rgb = img.convert('RGB')
    add_noise(img_rgb, intensity=12)

    # Slight blur for organic feel
    img_rgb = img_rgb.filter(ImageFilter.GaussianBlur(radius=0.4))

    return img_rgb


def create_document():
    """Create the Word document with blood-letter images."""
    doc = Document()

    for section in doc.sections:
        section.top_margin = Cm(0.3)
        section.bottom_margin = Cm(0.3)
        section.left_margin = Cm(1.2)
        section.right_margin = Cm(1.2)

    # Black page background
    bg = doc.element.makeelement(qn('w:background'), {})
    bg.set(qn('w:color'), '000000')
    doc.element.insert(0, bg)

    # ── Yandere confession lines (progressively shorter) ──
    lines = [
        '你 只 准 看 着 我 一 个 人',
        '敢看别人　就挖掉你的眼睛',
        '你是我的东西　别想逃',
        '逃跑就打断你的腿',
        '爱你爱到想杀你',
        '你的命是我的',
        '别 想 逃',
        '我  的',
    ]

    # Font sizes (in pt) — scalebox{2}=~24pt, +0.3→+4pt
    font_sizes = [28, 33, 38, 43, 48, 54, 60, 68]

    image_paths = []

    for i, (line, size) in enumerate(zip(lines, font_sizes)):
        print(f'Creating line {i+1}: {line} ({size}pt)...')

        # Create blood text image
        img = create_text_image(line, font_size_pt=size)

        # Save image
        img_path = OUT_DIR / f'line_{i+1:02d}.png'
        img.save(str(img_path), 'PNG')
        image_paths.append(img_path)

        # Add to Word document
        para = doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_before = Pt(4)
        para.paragraph_format.space_after = Pt(4)

        # Black paragraph shading (fallback behind image)
        pPr = para._p.get_or_add_pPr()
        shd = OxmlElement('w:shd')
        shd.set(qn('w:val'), 'clear')
        shd.set(qn('w:color'), 'auto')
        shd.set(qn('w:fill'), '000000')
        pPr.append(shd)

        # Add image
        run = para.add_run()
        run.add_picture(
            str(img_path),
            width=Inches(5.5 + i * 0.15)  # slightly wider for larger text
        )

    # Save
    output_path = r'c:\Users\ROG\mybot\src\plugins\xiaooan\yandere_blood_letter.docx'
    doc.save(output_path)
    print(f'\nSaved: {output_path}')
    print(f'Images saved in: {OUT_DIR}')


if __name__ == '__main__':
    create_document()
