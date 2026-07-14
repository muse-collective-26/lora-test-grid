import os

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont

import comfy.samplers
import folder_paths
from nodes import CLIPTextEncode, ConditioningZeroOut, LoraLoader, MAX_RESOLUTION, VAEDecode, common_ksampler

ASPECT_RATIOS = {
    "1:1  (1024x1024)": (1024, 1024),
    "4:3  (1152x896)": (1152, 896),
    "3:4  (896x1152)": (896, 1152),
    "3:2  (1216x832)": (1216, 832),
    "2:3  (832x1216)": (832, 1216),
    "16:9  (1344x768)": (1344, 768),
    "9:16  (768x1344)": (768, 1344),
}

LABEL_BAR_RATIO = 0.06
LABEL_BAR_MIN_PX = 28
GRID_COLUMNS = 3
TILE_GAP = 6

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]


def _load_font(size):
    for path in _FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _tensor_to_pil(img_tensor):
    arr = (img_tensor.clamp(0, 1).cpu().numpy()[0] * 255.0).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _pil_to_tensor(img):
    arr = np.array(img).astype(np.float32) / 255.0
    return torch.from_numpy(arr).unsqueeze(0)


def _label_tile(img, label):
    img = img.copy()
    w, h = img.size
    bar_h = max(LABEL_BAR_MIN_PX, int(h * LABEL_BAR_RATIO))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rectangle([0, h - bar_h, w, h], fill=(0, 0, 0, 190))
    font = _load_font(max(14, int(bar_h * 0.55)))
    text = label
    max_w = w - 16
    while draw.textlength(text, font=font) > max_w and len(text) > 4:
        text = text[:-4] + "..."
    tx, ty, tx2, ty2 = draw.textbbox((0, 0), text, font=font)
    text_h = ty2 - ty
    draw.text((8, h - bar_h + (bar_h - text_h) / 2 - ty), text, fill=(255, 255, 255, 255), font=font)
    return img


def _build_grid(tiles, columns, tile_w, tile_h):
    n = len(tiles)
    rows = (n + columns - 1) // columns
    grid_w = columns * tile_w + (columns - 1) * TILE_GAP
    grid_h = rows * tile_h + (rows - 1) * TILE_GAP
    canvas = Image.new("RGB", (grid_w, grid_h), (32, 32, 32))
    for idx, tile in enumerate(tiles):
        r, c = divmod(idx, columns)
        x = c * (tile_w + TILE_GAP)
        y = r * (tile_h + TILE_GAP)
        canvas.paste(tile, (x, y))
    return canvas


class LoraTestGrid:
    @classmethod
    def INPUT_TYPES(cls):
        lora_list = ["None"] + folder_paths.get_filename_list("loras")
        required = {
            "model": ("MODEL", {"tooltip": "Base model. A baseline (no-LoRA) tile is always rendered from this."}),
            "clip": ("CLIP", {"tooltip": "Base CLIP."}),
            "vae": ("VAE", {"tooltip": "VAE used to build the empty latent and decode results."}),
            "trigger": ("STRING", {"default": "", "tooltip": "Trigger word(s), prepended before the prompt, e.g. zxq_marilyn"}),
            "prompt": ("STRING", {"multiline": True, "dynamicPrompts": True, "default": ""}),
            "aspect_ratio": (list(ASPECT_RATIOS.keys()), {"default": "1:1  (1024x1024)"}),
            "seed": ("INT", {"default": 0, "min": 0, "max": 0xffffffffffffffff, "control_after_generate": True}),
            "steps": ("INT", {"default": 8, "min": 1, "max": 10000}),
            "cfg": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 100.0, "step": 0.1, "round": 0.01}),
            "sampler_name": (comfy.samplers.KSampler.SAMPLERS,),
            "scheduler": (comfy.samplers.KSampler.SCHEDULERS,),
        }
        optional = {
            "use_master_strength": ("BOOLEAN", {"default": False, "label_on": "master strength", "label_off": "per-lora strength", "tooltip": "When on, master_strength overrides every LoRA's individual strength below."}),
            "master_strength": ("FLOAT", {"default": 1.0, "min": -5.0, "max": 5.0, "step": 0.01}),
        }
        for i in range(1, 7):
            optional[f"lora_{i}"] = (lora_list, {"default": "None"})
            optional[f"strength_{i}"] = ("FLOAT", {"default": 1.0, "min": -5.0, "max": 5.0, "step": 0.01})
        return {"required": required, "optional": optional}

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("grid",)
    FUNCTION = "run"
    CATEGORY = "testing/lora"
    DESCRIPTION = "Runs a shared prompt against a base model and up to 6 LoRAs, then tiles the results into one labeled comparison grid."

    def run(self, model, clip, vae, trigger, prompt, aspect_ratio, seed, steps, cfg, sampler_name, scheduler, **kwargs):
        width, height = ASPECT_RATIOS[aspect_ratio]

        trigger = trigger.strip()
        prompt = prompt.strip()
        if trigger and prompt:
            full_prompt = f"{trigger}, {prompt}"
        else:
            full_prompt = trigger or prompt

        use_master_strength = kwargs.get("use_master_strength", False)
        master_strength = kwargs.get("master_strength", 1.0)

        slots = [("Base (no LoRA)", None, 0.0, 0.0)]
        for i in range(1, 7):
            lora_name = kwargs.get(f"lora_{i}", "None")
            if not lora_name or lora_name == "None":
                continue
            strength = master_strength if use_master_strength else kwargs.get(f"strength_{i}", 1.0)
            slots.append((lora_name, lora_name, strength, strength))

        pixels = torch.full((1, height, width, 3), 0.5)

        text_encoder = CLIPTextEncode()
        zero_out = ConditioningZeroOut()
        lora_loader = LoraLoader()
        vae_decode = VAEDecode()

        tiles = []
        for label, lora_name, strength_model, strength_clip in slots:
            m, c = model, clip
            if lora_name is not None:
                m, c = lora_loader.load_lora(model, clip, lora_name, strength_model, strength_clip)

            positive = text_encoder.encode(c, full_prompt)[0]
            negative = zero_out.zero_out(positive)[0]

            latent = {"samples": vae.encode(pixels)}
            sampled = common_ksampler(m, seed, steps, cfg, sampler_name, scheduler, positive, negative, latent)[0]
            image = vae_decode.decode(vae, sampled)[0]

            tile_label = label if lora_name is None else f"{os.path.splitext(label)[0]}  ({strength_model:g})"
            tile_img = _tensor_to_pil(image)
            tiles.append(_label_tile(tile_img, tile_label))

        grid = _build_grid(tiles, GRID_COLUMNS, width, height)
        return (_pil_to_tensor(grid),)


NODE_CLASS_MAPPINGS = {
    "LoraTestGrid": LoraTestGrid,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "LoraTestGrid": "LoRA Test Grid",
}
