import base64
import io
import json
import os
import re
from io import BytesIO

import streamlit as st
from dotenv import load_dotenv
from groq import Groq
from PIL import Image, ImageDraw, ImageFont

load_dotenv()
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")

st.set_page_config(page_title="The AI X-Ray Vision", page_icon="🧪", layout="centered")

client = Groq(api_key=GROQ_API_KEY)
st.session_state.setdefault("xray_outputs", [])

PROMPT = """Analyze this image and return ONLY valid JSON.
Identify all clearly visible important objects in the image.
For each object, return: name, short_label, fun_metadata, confidence, box
The "box" must use percentages 0 to 100 with x, y, w, h.
Rules:
- Include all clearly visible important objects
- Do not guess hidden or unclear objects
- If unsure, skip the object
- Keep labels short and kid-friendly
- Confidence must be one of: high, medium, low
- Never identify a real person by name
- If a person appears, use generic labels like "person", "smiling adult", "child", or "seated person"
- Do not guess identity, age, profession, or relationship
- Return JSON only
Format:
{"scene_title":"short futuristic title","objects":[{"name":"person","short_label":"smiling adult","fun_metadata":"person detected near the center","confidence":"high","box":{"x":20,"y":10,"w":25,"h":60}}]}"""

PERSON_WORDS = {
    "person", "people", "adult", "child", "children", "kid", "kids", "baby", "toddler",
    "man", "men", "woman", "women", "boy", "girl", "lady", "guy", "human", "teenager",
}
SAFE_LABELS = {"person", "smiling adult", "child", "seated person"}

st.title("🧪 The AI X-Ray Vision")
st.write("Upload a real photo and turn it into AI scanner images.")
st.markdown(
    "This app scans your image, finds important objects, "
    "and creates clean scanner-style images in smaller groups."
)


def parse_json(text):
    # Some models add <think> text or extra words around the JSON; keep only the JSON part.
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def analyze_image(file):
    encoded = base64.b64encode(file.getvalue()).decode()
    response = client.chat.completions.create(
        model=GROQ_VISION_MODEL,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:{file.type};base64,{encoded}"}},
            ],
        }],
        temperature=0.2,
        max_completion_tokens=2000,
        response_format={"type": "json_object"},
    )
    return parse_json(response.choices[0].message.content)


def normalise_box(box):
    # Expects percentages 0-100; also copes with 0-1 or 0-1000 scales.
    try:
        x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    top = max(x + w, y + h)
    scale = 100 if top <= 1.0 else 0.1 if top > 100 else 1
    return {"x": x * scale, "y": y * scale, "w": w * scale, "h": h * scale}


def px(box, w, h):
    values = [box["x"], box["y"], box["x"] + box["w"], box["y"] + box["h"]]
    return tuple(max(0, min(int(v * s / 100), s - 1)) for v, s in zip(values, (w, h, w, h)))


def is_person(item):
    text = f"{item.get('name', '')} {item.get('short_label', '')}".lower()
    return bool(set(re.findall(r"[a-z]+", text)) & PERSON_WORDS)


def prepare_objects(items):
    seen, output = set(), []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip().lower()
        label = str(item.get("short_label", "")).strip().lower()
        confidence = str(item.get("confidence", "low")).strip().lower()
        box = normalise_box(item.get("box"))
        if not name or confidence not in {"high", "medium"} or box is None:
            continue
        item["box"] = box
        item["name"], item["short_label"] = name, label or name
        if is_person(item):
            item["name"] = "person"
            if label not in SAFE_LABELS:
                item["short_label"] = "person"
            item["fun_metadata"] = "person detected"
        key = (item["name"], item["short_label"], round(box["x"] / 5), round(box["y"] / 5))
        if key not in seen:
            seen.add(key)
            output.append(item)
    return output


def groups(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


def fonts():
    sizes = (28, 18, 14)
    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "Helvetica.ttc"):
        try:
            return [ImageFont.truetype(name, s) for s in sizes]
        except OSError:
            continue
    return [ImageFont.load_default(size=s) for s in sizes]


def hud(img, scene, objects, page, total):
    img = img.convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = img.size
    title_font, label_font, small_font = fonts()
    green = (57, 255, 20, 255)
    panel = (0, 20, 10, 185)
    red = (255, 60, 60, 255)

    draw.rectangle((20, 20, w - 20, 70), fill=panel)
    draw.text((35, 32), f"[ {str(scene).upper()} [{page}/{total}] ]", fill=green, font=title_font)
    draw.ellipse((w - 120, 28, w - 104, 44), fill=red)
    draw.text((w - 96, 26), "REC", fill=green, font=label_font)

    for obj in objects:
        x1, y1, x2, y2 = px(obj["box"], w, h)
        draw.rectangle((x1, y1, x2, y2), outline=green, width=2)
        for a, b, c, d in [
            (x1, y1, x1 + 18, y1), (x1, y1, x1, y1 + 18),
            (x2, y1, x2 - 18, y1), (x2, y1, x2, y1 + 18),
            (x1, y2, x1 + 18, y2), (x1, y2, x1, y2 - 18),
            (x2, y2, x2 - 18, y2), (x2, y2, x2, y2 - 18),
        ]:
            draw.line((a, b, c, d), fill=green, width=3)

        label = obj["short_label"].upper()
        meta = str(obj.get("fun_metadata", "NO DATA"))[:45]
        conf = str(obj.get("confidence", "low")).upper()

        above = y1 - 55 >= 80                      # room for the label above the box?
        panel_y = y1 - 55 if above else min(h - 80, y2 + 10)
        panel_x1 = x1
        panel_x2 = min(w - 20, x1 + 320)
        panel_y2 = panel_y + 45
        draw.rectangle((panel_x1, panel_y, panel_x2, panel_y2), fill=panel, outline=green, width=2)
        draw.text((panel_x1 + 8, panel_y + 6), f"[ITEM] {label}", fill=green, font=label_font)
        draw.text((panel_x1 + 8, panel_y + 25), f"{meta} | CONF: {conf}", fill=green, font=small_font)
        draw.line(
            (panel_x1 + 20, panel_y2 if above else panel_y,
             x1 + 10, y1 + 10 if above else y2 - 10),
            fill=green, width=2,
        )

    draw.rectangle((20, h - 55, w - 20, h - 20), fill=panel)
    draw.text(
        (30, h - 45),
        f"OBJECTS IN THIS SCAN: {len(objects)}    |    SCAN MODE: ACTIVE",
        fill=green, font=label_font,
    )
    return Image.alpha_composite(img, overlay).convert("RGB")


def img_bytes(img):
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()


file = st.file_uploader("Upload a photo", type=["png", "jpg", "jpeg", "webp"])
group_size = st.selectbox("Objects per scanner image", [3, 4], index=1)

if file:
    st.image(Image.open(BytesIO(file.getvalue())), caption="Original Image", width="stretch")

if st.button("🛰️ Scan Image"):
    if not GROQ_API_KEY:
        st.error("Groq API key is missing. Please add it to your .env file.")
    elif not file:
        st.warning("Please upload an image first.")
    else:
        with st.spinner("Scanning your image..."):
            try:
                data = analyze_image(file)
                scene = data.get("scene_title", "AI SCAN MODE")
                object_groups = groups(prepare_objects(data.get("objects", [])), group_size)
                if not object_groups:
                    st.session_state.xray_outputs = []
                    st.warning("No clear objects found. Try a different photo.")
                else:
                    image = Image.open(BytesIO(file.getvalue()))
                    st.session_state.xray_outputs = [
                        hud(image, scene, group, i, len(object_groups))
                        for i, group in enumerate(object_groups, 1)
                    ]
                    st.success(f"Scan complete! Created {len(object_groups)} scanner image(s).")
            except Exception as error:
                st.error(f"Something went wrong: {error}")

if st.session_state.xray_outputs:
    st.markdown("## Scanner Results")
    for i, output in enumerate(st.session_state.xray_outputs, 1):
        st.image(output, caption=f"Scanner Image {i}", width="stretch")
        st.download_button(
            f"📥 Download Scanner Image {i}",
            img_bytes(output),
            f"ai_xray_vision_{i}.png",
            "image/png",
            key=f"download_{i}",
        )

