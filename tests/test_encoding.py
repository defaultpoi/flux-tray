"""Text read and written by the app is UTF-8 whatever the locale says: every call that takes text names the encoding."""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _is_text_call(call):
    """True for a subprocess call asked for text, or an open() of a file not in binary mode."""
    given = {k.arg: k.value for k in call.keywords}
    if any(isinstance(given.get(name), ast.Constant) and given[name].value is True for name in ('text', 'universal_newlines')):
        return True
    if not (isinstance(call.func, ast.Name) and call.func.id == 'open'):
        return False
    mode = call.args[1] if len(call.args) > 1 else given.get('mode')
    return mode is None or not any(isinstance(n, ast.Constant) and 'b' in str(n.value) for n in ast.walk(mode))


class TestTextIsUtf8(unittest.TestCase):
    def test_every_text_call_names_its_encoding(self):
        missing = []
        for folder in ('flux_tray', 'addons'):
            for path in sorted((ROOT / folder).rglob('*.py')):
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if isinstance(node, ast.Call) and _is_text_call(node) and 'encoding' not in {k.arg for k in node.keywords}:
                        missing.append(f'{path.relative_to(ROOT)}:{node.lineno}')
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
