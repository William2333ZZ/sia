"""One detector for Chinese text, shared by the checks that keep Chinese out of English text.

All CJK unified ideographs live in the BMP and in planes 2 and 3 of Unicode. Later
Unicode versions add ideographs only inside those planes, so covering the whole planes
catches every Han character, including those that the running Python's Unicode data
does not know yet (Extension I and Extension J, for example).
"""

import re

IDEOGRAPH_RANGES = (r"\u3400-\u4dbf"          # Extension A
                    r"\u4e00-\u9fff"          # Unified ideographs
                    r"\uf900-\ufaff"          # Compatibility ideographs
                    r"\U00020000-\U0002ffff"  # Plane 2: Extensions B-F and I, compatibility supplement
                    r"\U00030000-\U0003ffff")  # Plane 3: Extensions G, H and J, and later extensions
PUNCTUATION_RANGES = (r"\u3000-\u303f"        # CJK symbols and punctuation
                      r"\ufe30-\ufe4f"        # CJK compatibility forms
                      r"\uff00-\uffef")       # Fullwidth forms

IDEOGRAPHS = re.compile(f"[{IDEOGRAPH_RANGES}]")
CJK = re.compile(f"[{IDEOGRAPH_RANGES}{PUNCTUATION_RANGES}]")
