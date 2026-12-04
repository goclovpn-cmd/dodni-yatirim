import os
from PIL import Image, ImageDraw, ImageFont

KAYNAK_GORSEL = "logo.png"  # Varsa kendi PNG/JPG dosyanızın adını yazın
CIKT_ICO = "app.ico"
BOYUTLAR = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]


def ikon_uret():
    if os.path.exists(KAYNAK_GORSEL):
        img = Image.open(KAYNAK_GORSEL).convert("RGBA")
        img.save(CIKT_ICO, format="ICO", sizes=BOYUTLAR)
        print(f"Hazır görselden ikon oluşturuldu: {CIKT_ICO}")
        return

    base = Image.new("RGBA", (256, 256), (7, 10, 14, 255))
    draw = ImageDraw.Draw(base)

    # Dış çerçeve ve iç panel
    draw.rounded_rectangle([12, 12, 244, 244], radius=36, fill=(13, 20, 28, 255), outline=(255, 183, 0, 255), width=8)
    draw.rounded_rectangle([28, 28, 228, 228], radius=24, fill=(18, 29, 41, 255), outline=(0, 210, 255, 180), width=3)

    # Üst vurgu çizgisi
    draw.line([(54, 68), (202, 68)], fill=(255, 183, 0, 255), width=5)

    # Metin çizimi
    font = None
    for font_adi in ["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"]:
        try:
            font = ImageFont.truetype(font_adi, 86)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    metin = "DY"
    bbox = draw.textbbox((0, 0), metin, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    x = (256 - w) // 2
    y = ((256 - h) // 2) + 8

    draw.text((x + 3, y + 3), metin, font=font, fill=(0, 0, 0, 200))
    draw.text((x, y), metin, font=font, fill=(238, 245, 252, 255))

    # Alt küçük etiket
    try:
        alt_font = ImageFont.truetype("arialbd.ttf", 22)
    except OSError:
        alt_font = ImageFont.load_default()
    alt_metin = "DODNI"
    abbox = draw.textbbox((0, 0), alt_metin, font=alt_font)
    aw = abbox[2] - abbox[0]
    draw.text(((256 - aw) // 2, 184), alt_metin, font=alt_font, fill=(255, 183, 0, 255))

    base.save(CIKT_ICO, format="ICO", sizes=BOYUTLAR)
    print(f"Özel ikon oluşturuldu: {CIKT_ICO}")


if __name__ == "__main__":
    ikon_uret()