import os
import re
import math
from PIL import Image, ImageDraw, ImageFilter

def test_mock_render(prompt: str, filename: str):
    width, height = 512, 512
    base_img = Image.new("RGB", (width, height), (245, 245, 247))
    draw = ImageDraw.Draw(base_img)

    for y in range(height):
        ratio = y / float(height)
        r = int(248 - (ratio * 16))
        g = int(248 - (ratio * 14))
        b = int(250 - (ratio * 12))
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Spotlight
    spotlight = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(spotlight)
    spot_cx = int(width * 0.48)
    spot_cy = int(height * 0.42)
    s_rad = int(width * 0.44)
    s_draw.ellipse(
        [spot_cx - s_rad, spot_cy - s_rad, spot_cx + s_rad, spot_cy + s_rad],
        fill=(255, 255, 255, 110),
    )
    spotlight = spotlight.filter(ImageFilter.GaussianBlur(50))
    base_img.paste(spotlight, (0, 0), spotlight)

    # Pedestal
    pedestal_y = int(height * 0.68)
    pedestal_w = int(width * 0.58)
    pedestal_h = int(height * 0.22)
    ped_left = (width - pedestal_w) // 2
    ped_right = ped_left + pedestal_w

    # Shadow
    shadow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(shadow_layer)
    for i in range(12, 0, -1):
        alpha = int(7 * (13 - i))
        pad = i * 3
        sh_draw.ellipse(
            [ped_left - pad, pedestal_y + int(pedestal_h * 0.6) - i, ped_right + pad, pedestal_y + pedestal_h + (pad // 2)],
            fill=(170, 175, 185, alpha),
        )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(8))
    base_img.paste(shadow_layer, (0, 0), shadow_layer)

    draw = ImageDraw.Draw(base_img)
    draw.rounded_rectangle([ped_left, pedestal_y, ped_right, pedestal_y + pedestal_h], radius=8, fill=(232, 235, 240), outline=(215, 218, 224), width=1)
    top_ellipse = [ped_left, pedestal_y - int(pedestal_h * 0.25), ped_right, pedestal_y + int(pedestal_h * 0.35)]
    draw.ellipse(top_ellipse, fill=(242, 244, 247), outline=(220, 223, 228), width=1)

    # Product category discrimination
    prompt_lower = (prompt or "").lower()
    is_planter_or_pot = bool(re.search(r"\b(planter|pot|vase|container|urn|bowl)\b", prompt_lower))
    has_botanical = bool(re.search(r"\b(succulent|aeonium|black rose|pinkflower|flower|rose|blossom|bloom|botanical|foliage|leaf|herb|fern|flora|plant)\b", prompt_lower))
    is_empty_planter = is_planter_or_pot and ("empty" in prompt_lower or not has_botanical or "ceramic planter" in prompt_lower and "plant" not in prompt_lower.replace("planter", ""))

    pot_w = int(width * 0.32)
    pot_h = int(height * 0.22)
    pot_cx = width // 2
    pot_bottom = pedestal_y + int(pedestal_h * 0.05)
    pot_top = pot_bottom - pot_h
    pot_left = pot_cx - (pot_w // 2)
    pot_right = pot_cx + (pot_w // 2)

    if is_empty_planter:
        # Category A: Empty Ceramic Planter
        # Contact shadow
        p_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ps_draw = ImageDraw.Draw(p_shadow)
        for i in range(8, 0, -1):
            alpha = int(12 * (9 - i))
            ps_draw.ellipse(
                [pot_left - i * 2, pot_bottom - int(pot_h * 0.1) - i, pot_right + i * 2, pot_bottom + int(pot_h * 0.15) + i],
                fill=(140, 145, 155, alpha),
            )
        p_shadow = p_shadow.filter(ImageFilter.GaussianBlur(5))
        base_img.paste(p_shadow, (0, 0), p_shadow)

        draw = ImageDraw.Draw(base_img)
        taper = int(pot_w * 0.10)
        pot_poly = [
            (pot_left, pot_top + int(pot_h * 0.12)),
            (pot_right, pot_top + int(pot_h * 0.12)),
            (pot_right - taper, pot_bottom),
            (pot_left + taper, pot_bottom),
        ]
        draw.polygon(pot_poly, fill=(224, 214, 204), outline=(190, 180, 170))
        # Glaze highlights
        draw.line([(pot_cx - int(pot_w * 0.18), pot_top + int(pot_h * 0.15)), (pot_cx - int(pot_w * 0.18) + (taper // 2), pot_bottom - 2)], fill=(245, 238, 232), width=3)
        # Outer rim
        rim_h = int(pot_h * 0.22)
        rim_box = [pot_left - 2, pot_top, pot_right + 2, pot_top + rim_h]
        draw.ellipse(rim_box, fill=(232, 222, 212), outline=(190, 180, 170), width=1)
        # Empty interior cavity shadow (visible depth, no plant, no soil)
        cavity_box = [pot_left + 6, pot_top + 3, pot_right - 6, pot_top + int(rim_h * 0.82)]
        draw.ellipse(cavity_box, fill=(110, 100, 95))
        deep_cavity = [pot_left + 16, pot_top + 6, pot_right - 16, pot_top + int(rim_h * 0.65)]
        draw.ellipse(deep_cavity, fill=(75, 68, 65))

    elif any(k in prompt_lower for k in ["pinkflower", "pink flower", "pink blossom", "pink blooms", "pink petals", "pink rose"]) or ("pink" in prompt_lower and "flower" in prompt_lower):
        # Category B: Pinkflower Plant
        p_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ps_draw = ImageDraw.Draw(p_shadow)
        for i in range(8, 0, -1):
            alpha = int(12 * (9 - i))
            ps_draw.ellipse(
                [pot_left - i * 2, pot_bottom - int(pot_h * 0.1) - i, pot_right + i * 2, pot_bottom + int(pot_h * 0.15) + i],
                fill=(140, 145, 155, alpha),
            )
        p_shadow = p_shadow.filter(ImageFilter.GaussianBlur(5))
        base_img.paste(p_shadow, (0, 0), p_shadow)

        draw = ImageDraw.Draw(base_img)
        taper = int(pot_w * 0.12)
        pot_poly = [
            (pot_left, pot_top + int(pot_h * 0.12)),
            (pot_right, pot_top + int(pot_h * 0.12)),
            (pot_right - taper, pot_bottom),
            (pot_left + taper, pot_bottom),
        ]
        draw.polygon(pot_poly, fill=(215, 222, 225), outline=(180, 188, 192))
        draw.line([(pot_cx - int(pot_w * 0.15), pot_top + int(pot_h * 0.15)), (pot_cx - int(pot_w * 0.15) + (taper // 2), pot_bottom - 2)], fill=(240, 245, 248), width=3)
        rim_h = int(pot_h * 0.2)
        rim_box = [pot_left - 2, pot_top, pot_right + 2, pot_top + rim_h]
        draw.ellipse(rim_box, fill=(225, 230, 235), outline=(180, 188, 192), width=1)
        soil_box = [pot_left + 4, pot_top + 2, pot_right - 4, pot_top + int(rim_h * 0.85)]
        draw.ellipse(soil_box, fill=(55, 42, 35))

        # Green botanical stems and serrated foliage
        botanical_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        b_draw = ImageDraw.Draw(botanical_layer)
        stem_color = (48, 105, 52)
        # Stems
        b_draw.line([(pot_cx, pot_top + int(rim_h * 0.4)), (pot_cx - 40, pot_top - 60)], fill=stem_color, width=4)
        b_draw.line([(pot_cx, pot_top + int(rim_h * 0.4)), (pot_cx + 45, pot_top - 65)], fill=stem_color, width=4)
        b_draw.line([(pot_cx, pot_top + int(rim_h * 0.4)), (pot_cx, pot_top - 95)], fill=stem_color, width=4)
        b_draw.line([(pot_cx - 20, pot_top - 30), (pot_cx - 70, pot_top - 20)], fill=stem_color, width=3)
        b_draw.line([(pot_cx + 20, pot_top - 30), (pot_cx + 70, pot_top - 25)], fill=stem_color, width=3)

        # Green leaves
        leaves = [
            (pot_cx - 50, pot_top - 40, 22, 14, 25),
            (pot_cx + 52, pot_top - 42, 22, 14, -25),
            (pot_cx - 25, pot_top - 80, 20, 12, 40),
            (pot_cx + 25, pot_top - 85, 20, 12, -40),
            (pot_cx - 70, pot_top - 15, 24, 12, 10),
            (pot_cx + 70, pot_top - 20, 24, 12, -10),
        ]
        for lx, ly, lrw, lrh, ang in leaves:
            b_draw.ellipse([lx - lrw, ly - lrh, lx + lrw, ly + lrh], fill=(55, 125, 62, 240), outline=(38, 90, 44, 255))

        # Vibrant pink flower blossoms with layered petals
        flowers = [
            (pot_cx, pot_top - 105, 34),
            (pot_cx - 48, pot_top - 68, 28),
            (pot_cx + 52, pot_top - 72, 28),
            (pot_cx - 72, pot_top - 22, 22),
            (pot_cx + 72, pot_top - 28, 22),
        ]
        for fx, fy, frad in flowers:
            # 5-petal flower structure
            num_petals = 5
            for p in range(num_petals):
                ang = (p * 2 * math.pi / num_petals) - (math.pi / 2)
                px = fx + int(frad * 0.55 * math.cos(ang))
                py = fy + int(frad * 0.55 * math.sin(ang))
                prx = int(frad * 0.5)
                pry = int(frad * 0.5)
                # Outer pink petal
                b_draw.ellipse([px - prx, py - pry, px + prx, py + pry], fill=(245, 120, 165, 245), outline=(215, 75, 125, 255), width=1)
                # Inner highlight
                b_draw.ellipse([px - prx // 2, py - pry // 2, px + prx // 2, py + pry // 2], fill=(255, 175, 205, 220))
            # Flower golden pistil center
            c_rad = max(4, int(frad * 0.22))
            b_draw.ellipse([fx - c_rad, fy - c_rad, fx + c_rad, fy + c_rad], fill=(255, 220, 75, 255), outline=(210, 160, 30, 255))

        base_img.paste(botanical_layer, (0, 0), botanical_layer)

    elif any(k in prompt_lower for k in ["black rose", "aeonium", "succulent", "dark rosette", "burgundy rosette"]):
        # Category C: Black Rose Succulent (Dark burgundy Aeonium rosette)
        p_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ps_draw = ImageDraw.Draw(p_shadow)
        for i in range(8, 0, -1):
            alpha = int(12 * (9 - i))
            ps_draw.ellipse(
                [pot_left - i * 2, pot_bottom - int(pot_h * 0.1) - i, pot_right + i * 2, pot_bottom + int(pot_h * 0.15) + i],
                fill=(140, 145, 155, alpha),
            )
        p_shadow = p_shadow.filter(ImageFilter.GaussianBlur(5))
        base_img.paste(p_shadow, (0, 0), p_shadow)

        draw = ImageDraw.Draw(base_img)
        taper = int(pot_w * 0.12)
        pot_poly = [
            (pot_left, pot_top + int(pot_h * 0.12)),
            (pot_right, pot_top + int(pot_h * 0.12)),
            (pot_right - taper, pot_bottom),
            (pot_left + taper, pot_bottom),
        ]
        draw.polygon(pot_poly, fill=(218, 206, 196), outline=(185, 175, 165))
        draw.line([(pot_cx - int(pot_w * 0.15), pot_top + int(pot_h * 0.15)), (pot_cx - int(pot_w * 0.15) + (taper // 2), pot_bottom - 2)], fill=(235, 228, 222), width=3)
        rim_h = int(pot_h * 0.2)
        rim_box = [pot_left - 2, pot_top, pot_right + 2, pot_top + rim_h]
        draw.ellipse(rim_box, fill=(225, 215, 205), outline=(185, 175, 165), width=1)
        soil_box = [pot_left + 4, pot_top + 2, pot_right - 4, pot_top + int(rim_h * 0.85)]
        draw.ellipse(soil_box, fill=(55, 42, 35))

        foliage_center_x = pot_cx
        foliage_center_y = pot_top + int(rim_h * 0.3)
        layers = [
            (14, int(width * 0.075), int(height * 0.095), int(width * 0.16), (36, 24, 32), (58, 38, 48)),
            (12, int(width * 0.065), int(height * 0.085), int(width * 0.12), (42, 28, 36), (68, 45, 56)),
            (10, int(width * 0.055), int(height * 0.072), int(width * 0.08), (48, 32, 40), (80, 52, 62)),
            (8, int(width * 0.045), int(height * 0.058), int(width * 0.048), (35, 42, 36), (65, 82, 68)),
            (6, int(width * 0.035), int(height * 0.045), int(width * 0.022), (32, 62, 42), (55, 105, 72)),
            (4, int(width * 0.022), int(height * 0.030), int(width * 0.008), (42, 85, 55), (75, 135, 90)),
        ]
        foliage_img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        f_draw = ImageDraw.Draw(foliage_img)
        for layer_idx, (num_leaves, rx, ry, dist, fill_c, border_c) in enumerate(layers):
            angle_step = (2 * math.pi) / num_leaves
            phase = (layer_idx * 0.28)
            for i in range(num_leaves):
                angle = (i * angle_step) + phase
                lx = foliage_center_x + int(dist * math.cos(angle))
                ly = foliage_center_y + int(dist * math.sin(angle) * 0.72)
                leaf_box = [lx - rx, ly - ry, lx + rx, ly + ry]
                f_draw.ellipse(leaf_box, fill=(*fill_c, 245), outline=(*border_c, 255), width=1)
                inner_rx = max(1, rx // 3)
                inner_ry = max(1, ry // 2)
                f_draw.ellipse([lx - inner_rx, ly - inner_ry, lx + inner_rx, ly + inner_ry], fill=(*border_c, 160))
        base_img.paste(foliage_img, (0, 0), foliage_img)

    else:
        # Category D: Generic commercial vessel
        vessel_w = int(width * 0.28)
        vessel_h = int(height * 0.35)
        v_cx = width // 2
        v_bottom = pedestal_y + int(pedestal_h * 0.05)
        v_top = v_bottom - vessel_h
        v_left = v_cx - (vessel_w // 2)
        v_right = v_cx + (vessel_w // 2)

        v_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        vs_draw = ImageDraw.Draw(v_shadow)
        for i in range(8, 0, -1):
            alpha = int(12 * (9 - i))
            vs_draw.ellipse(
                [v_left - i * 2, v_bottom - int(vessel_h * 0.08) - i, v_right + i * 2, v_bottom + int(vessel_h * 0.12) + i],
                fill=(140, 145, 155, alpha),
            )
        v_shadow = v_shadow.filter(ImageFilter.GaussianBlur(5))
        base_img.paste(v_shadow, (0, 0), v_shadow)

        draw = ImageDraw.Draw(base_img)
        draw.rounded_rectangle([v_left, v_top, v_right, v_bottom], radius=16, fill=(215, 220, 226), outline=(180, 185, 192), width=1)
        draw.line([(v_cx - int(vessel_w * 0.2), v_top + 10), (v_cx - int(vessel_w * 0.2), v_bottom - 10)], fill=(240, 244, 248), width=3)

    # Mock Indicator Badge
    badge_w, badge_h = int(width * 0.44), int(height * 0.055)
    badge_x = width - badge_w - 12
    badge_y = 12
    badge_overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(badge_overlay)
    b_draw.rounded_rectangle([badge_x, badge_y, badge_x + badge_w, badge_y + badge_h], radius=6, fill=(25, 30, 40, 210), outline=(220, 120, 40, 240), width=1)
    b_draw.text((badge_x + 8, badge_y + 4), "[MOCK PREVIEW - DEMO ONLY]", fill=(255, 255, 255, 250))
    base_img.paste(badge_overlay, (0, 0), badge_overlay)

    base_img.save(filename, "PNG")
    print(f"Saved {filename}")

if __name__ == "__main__":
    os.makedirs("scratch", exist_ok=True)
    test_mock_render("Commercial studio product photograph of Black Rose plant, dark burgundy succulent rosette", "scratch/mock_black_rose.png")
    test_mock_render("Commercial studio product photograph of Pinkflower plant, vibrant pink blossoms and green foliage", "scratch/mock_pinkflower.png")
    test_mock_render("Commercial studio product photograph of Ceramic planter, minimalist empty terracotta ceramic pot", "scratch/mock_ceramic_planter.png")
