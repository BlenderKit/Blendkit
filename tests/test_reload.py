import ast
import os
import sys
import unittest


if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
else:
    sys.path.append(os.path.dirname(os.path.dirname(__file__)))
    __package__ = os.path.basename(os.path.dirname(__file__))


def _reloaded_modules(package):
    """Module names the ``"bpy" in locals()`` branch of ``__init__`` reloads."""
    with open(package.__file__, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    reload_branch = next(
        node
        for node in tree.body
        if isinstance(node, ast.If) and ast.unparse(node.test) == "'bpy' in locals()"
    )
    names = {
        call.args[0].id
        for stmt in reload_branch.body
        for call in ast.walk(stmt)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "reload"
    }
    return {getattr(package, name).__name__ for name in names if hasattr(package, name)}


class TestReloadOnUpdate(unittest.TestCase):
    def test_every_loaded_addon_module_is_reloaded(self):
        """An update without restart re-runs ``__init__``; a module left out keeps old code.

        Issue #2320: ``datas`` was never reloaded, so the new ``utils`` built the
        old ``datas.Prefs`` with a new field and every search raised TypeError.
        """
        package = sys.modules[__package__]
        own_modules = {
            name
            for name in sys.modules
            if name.startswith(f"{__package__}.")
            and name.split(".")[len(__package__.split("."))]
            # unpack_asset_bg runs only in a background Blender; here just its test loads it.
            not in {"tests", "bk_proxor", "lib", "unpack_asset_bg"}
            and not name.endswith("__init__")
            and not isinstance(getattr(sys.modules[name], "__path__", None), list)
        }
        self.assertEqual(own_modules - _reloaded_modules(package), set())
