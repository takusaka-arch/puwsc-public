"""Editor gutter: line numbers and the running / failed line marks (needs a display)."""
import unittest

try:
    import tkinter as tk
    from tkinter.scrolledtext import ScrolledText
    _root = tk.Tk()
    _root.destroy()
except Exception:  # no tkinter or no display
    tk = None


@unittest.skipIf(tk is None, "Tk が使えない環境")
class LineNumbersTest(unittest.TestCase):
    def setUp(self):
        from puwsc.line_numbers import attach_line_numbers
        self.root = tk.Tk()
        self.root.geometry("400x300")
        self.text = ScrolledText(self.root, wrap="none")
        self.text.pack(fill="both", expand=True)
        self.gutter = attach_line_numbers(self.text)
        self.text.insert("1.0", "\n".join(f"PRINT {i}" for i in range(1, 201)))
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def numbers(self):
        c = self.gutter.canvas
        return [c.itemcget(i, "text") for i in c.find_all() if c.type(i) == "text"]

    def test_numbers_follow_scrolling(self):
        self.assertEqual(self.numbers()[:3], ["1", "2", "3"])
        self.text.yview("120.0")
        self.root.update()
        self.assertEqual(self.numbers()[0], "120")

    def test_current_and_error_marks(self):
        self.gutter.set_current(150)
        self.root.update()
        self.assertEqual(self.text.tag_ranges("puwsc_current")[0].string, "150.0")
        self.assertIn("▶", self.numbers())
        self.assertIn("150", self.numbers())
        self.gutter.set_error(151)
        self.root.update()
        self.assertEqual(self.text.tag_ranges("puwsc_current"), ())
        self.assertEqual(self.text.tag_ranges("puwsc_error")[0].string, "151.0")
        self.assertIn("✖", self.numbers())
        self.gutter.clear()
        self.root.update()
        self.assertEqual(self.text.tag_ranges("puwsc_error"), ())
        self.assertNotIn("✖", self.numbers())

    def test_marks_work_on_a_read_only_editor(self):
        self.text.configure(state="disabled")
        self.gutter.set_current(3)
        self.assertEqual(self.text.tag_ranges("puwsc_current")[0].string, "3.0")


if __name__ == "__main__":
    unittest.main()
