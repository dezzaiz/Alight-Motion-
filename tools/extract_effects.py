#!/usr/bin/env python3
"""Extract the visual-effect database (GLSL) bundled inside Alight Motion.

Alight Motion ships every visual effect as an XML file in assets/effects/.
Each file declares parameters and the GLSL shader used by the GPU renderer.
We turn them into one JSON file so the API can expose them / run them later.
"""
import json
import os
import sys
import xml.etree.ElementTree as ET


def parse_param(el):
    """<spinner id=.. default=.. min=.. max=.. type=..> -> dict"""
    p = {
        "kind": el.tag,
        "id": el.get("id"),
        "default": el.get("default"),
        "label": el.get("label"),
        "type": el.get("type"),
    }
    for k in ("min", "max", "step", "ticks", "snap"):
        if el.get(k) is not None:
            p[k] = el.get(k)
    if el.tag == "selector":
        p["choices"] = [
            {"label": c.get("label"), "value": c.get("value")}
            for c in el.findall("choice")
        ]
    return p


def parse_effect(path):
    root = ET.parse(path).getroot()
    eff = {
        "id": root.get("id"),
        "name": root.get("name"),
        "desc": root.get("desc"),
        "category": root.get("category"),
        "tags": [t.strip() for t in (root.get("tags") or "").split(",") if t.strip()],
        "internal": root.get("internal") == "true",
        "thumb": root.get("thumb"),
        "file": os.path.basename(path),
        "params": [],
        "shaders": {},
        "presets": [],
    }

    params = root.find("params")
    if params is not None:
        for child in params:
            if child.tag == "section":
                eff["params"].append({"kind": "section", "text": child.get("text")})
            elif child.tag == "texture":
                eff["params"].append(
                    {"kind": "texture", "id": child.get("id"), "srcType": child.get("srcType")}
                )
            else:
                eff["params"].append(parse_param(child))

    for sh in root.findall("shader"):
        eff["shaders"][sh.get("type") or "fragment"] = {
            "precision": sh.get("precision"),
            "code": (sh.text or "").strip(),
        }

    for pre in root.iter("preset"):
        eff["presets"].append(dict(pre.attrib))
    return eff


def main(src, dst):
    out = []
    for f in sorted(os.listdir(src)):
        if not f.endswith(".xml"):
            continue
        try:
            out.append(parse_effect(os.path.join(src, f)))
        except Exception as e:  # noqa: BLE001 - keep going on malformed files
            print(f"skip {f}: {e}", file=sys.stderr)
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "source": "com.alightcreative.motion 5.0.273.1028425 / assets/effects",
                "count": len(out),
                "effects": out,
            },
            fh,
            indent=1,
            ensure_ascii=False,
        )
    print(f"{len(out)} effects -> {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
