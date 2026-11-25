
from PIL import Image, ImageDraw, ImageFont

img = Image.new("RGB", (1200, 1500), "white")
draw = ImageDraw.Draw(img)

font = ImageFont.load_default(size=32)
bold = ImageFont.load_default(size=40)

lines = [
    ("ABC TECHNOLOGIES", bold),
    ("TAX INVOICE", bold),
    ("", font),
    ("Invoice Number: INV-2026-001", font),
    ("Invoice Date: 24-11-2026", font),
    ("Vendor GSTIN: 33ABCDE1234F1Z5", font),
    ("", font),
    ("Customer: XYZ Solutions", font),
    ("", font),
    ("Description       Amount", bold),
    ("Software Services  10000", font),
    ("", font),
    ("Subtotal:          10000", font),
    ("CGST (9%):           900", font),
    ("SGST (9%):           900", font),
    ("Total Amount:     11800", bold),
]

y = 100

for text, current_font in lines:
    draw.text((100, y), text, fill="black", font=current_font)
    y += 75

img.save("sample_invoice.png")

print("Sample invoice created successfully!")
