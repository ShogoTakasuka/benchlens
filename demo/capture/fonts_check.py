"""Inspect fonts Chromium actually used, including descendants/pseudo-elements."""


class NonNotoFontError(RuntimeError):
    pass


def verify_noto_fonts(page):
    page.evaluate("document.fonts.ready")
    session = page.context.new_cdp_session(page)
    families = set()
    try:
        session.send("DOM.enable")
        session.send("CSS.enable")
        root = session.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]

        def inspect(node):
            if node.get("nodeType") == 1:
                fonts = session.send("CSS.getPlatformFontsForNode", {"nodeId": node["nodeId"]})["fonts"]
                families.update(font["familyName"] for font in fonts if font["glyphCount"] > 0)
            for key in ("children", "shadowRoots", "pseudoElements"):
                for child in node.get(key, []):
                    inspect(child)
            if "contentDocument" in node:
                inspect(node["contentDocument"])

        inspect(root)
        invalid = sorted(family for family in families if "Noto" not in family)
        if invalid:
            raise NonNotoFontError("Non-Noto rendered font families: " + ", ".join(invalid))
        if not families:
            raise RuntimeError("No rendered fonts found in final scene")
        return sorted(families)
    finally:
        session.detach()
