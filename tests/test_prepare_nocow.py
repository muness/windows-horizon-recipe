import importlib.machinery
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_loader(
    'horizon_recipe',
    importlib.machinery.SourceFileLoader('horizon_recipe', str(ROOT / 'recipe')),
)
recipe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recipe)


class DisableCowTest(unittest.TestCase):
    def test_sets_nocow_when_chattr_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'vm'
            target.mkdir()
            ok = mock.Mock(returncode=0)
            with mock.patch.object(recipe.shutil, 'which', return_value='/usr/bin/chattr'), \
                 mock.patch.object(recipe.subprocess, 'run', return_value=ok) as run:
                recipe.disable_cow(target)
            run.assert_called_once_with(
                ['/usr/bin/chattr', '+C', str(target)],
                stdout=recipe.subprocess.DEVNULL,
                stderr=recipe.subprocess.DEVNULL,
                check=False,
            )

    def test_noop_when_chattr_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'vm'
            target.mkdir()
            with mock.patch.object(recipe.shutil, 'which', return_value=None), \
                 mock.patch.object(recipe.subprocess, 'run') as run:
                recipe.disable_cow(target)
            run.assert_not_called()

    def test_silent_on_non_btrfs_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'vm'
            target.mkdir()
            fail = mock.Mock(returncode=1)
            ext4 = mock.Mock(returncode=0, stdout='ext2/ext3\n')
            with mock.patch.object(recipe.shutil, 'which', side_effect=['/usr/bin/chattr', '/usr/bin/stat']), \
                 mock.patch.object(recipe.subprocess, 'run', side_effect=[fail, ext4]):
                recipe.disable_cow(target)


if __name__ == '__main__':
    unittest.main()
