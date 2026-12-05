import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ReviewStaticChecks(unittest.TestCase):
    def test_all_python_files_parse(self):
        files = list(ROOT.rglob("*.py"))
        self.assertTrue(files, "Nenhum arquivo Python encontrado.")
        for path in files:
            if any(part in {".git", ".venv", "venv", "__pycache__"} for part in path.parts):
                continue
            with self.subTest(path=str(path.relative_to(ROOT))):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def test_login_selector_has_all_visible_roles(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        match = re.search(
            r'<select\\s+name="role"[^>]*>(.*?)</select>',
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match, "Seletor de perfil não encontrado na tela de login.")
        selector = match.group(0)
        self.assertRegex(selector, r'\\bsize="4"')
        for value in ("MASTER", "COMPANY_ADMIN", "COLLABORATOR"):
            with self.subTest(role=value):
                self.assertIn(f'value="{value}"', selector)


if __name__ == "__main__":
    unittest.main()
