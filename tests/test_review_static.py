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

    def test_login_has_explicit_mobile_friendly_role_choices(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        start = source.index('<fieldset class="login-role-picker"')
        end = source.index("</fieldset>", start) + len("</fieldset>")
        selector = source[start:end]
        self.assertIn('type="radio"', selector)
        self.assertIn('name="role"', selector)
        self.assertIn('required', selector)
        for value in ("MASTER", "COMPANY_ADMIN", "COLLABORATOR"):
            with self.subTest(role=value):
                self.assertIn(f'value="{value}"', selector)

    def test_server_rejects_missing_or_mismatched_role(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn(
            'selected_role not in (ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)',
            source,
        )
        self.assertIn('or selected_role != user.role', source)


if __name__ == "__main__":
    unittest.main()
