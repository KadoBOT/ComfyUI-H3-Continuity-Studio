import json
import unittest

from h3_continuity import timeline
from tests.python.helpers import box, document, parse


class ClipColorLabelTests(unittest.TestCase):
    def test_parse_defaults_color_empty_when_omitted_or_blank(self):
        parsed = parse([
            box("b1", 24, "Opening shot."),
            box("b2", 24, "Blank color.", color=""),
            box("b3", 24, "Whitespace color.", color="   "),
            box("b4", 24, "Null color.", color=None),
        ])
        self.assertEqual([b.color for b in parsed.boxes], ["", "", "", ""])

    def test_parse_accepts_and_normalizes_valid_hex_colors(self):
        parsed = parse([
            box("b1", 24, "Blue shot.", color="#4ea1f3"),
            box("b2", 24, "Red shot.", color=" #E0605A "),
        ])
        self.assertEqual(parsed.boxes[0].color, "#4EA1F3")
        self.assertEqual(parsed.boxes[1].color, "#E0605A")

    def test_parse_rejects_invalid_color_values(self):
        for bad in ("red", "#4ea", "#4EA1F3FF", "#GGGGGG", "4EA1F3", 123, True, ["blue"]):
            with self.subTest(bad=bad):
                raw = json.dumps(document([box("b1", 24, "Bad color.", color=bad)]))
                with self.assertRaises(ValueError):
                    timeline.parse(raw)

    def test_changing_color_does_not_change_layout_key(self):
        plain = parse([
            box("b1", 24, "Shot one."),
            box("b2", 24, "Shot two.", cut=True),
        ])
        colored = parse([
            box("b1", 24, "Shot one.", color="#4EA1F3"),
            box("b2", 24, "Shot two.", cut=True, color="#E0605A"),
        ])
        self.assertEqual(timeline.layout_key(plain, 0), timeline.layout_key(colored, 0))
        self.assertEqual(timeline.layout_key(plain, 1), timeline.layout_key(colored, 1))


if __name__ == "__main__":
    unittest.main()
