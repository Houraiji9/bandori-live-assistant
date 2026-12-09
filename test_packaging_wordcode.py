import dis
import importlib.util
from pathlib import Path
import runpy
import sys
from types import CodeType
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.version_info[:2] == (3, 9), 'Build scanner targets CPython 3.9 wordcode')
class BuildScannerTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent / 'packaging/modulegraph_wordcode.py'
        self.scan = runpy.run_path(str(path))['iterate_instructions']

    def test_nested_modules_keep_order_and_separators(self):
        assignments = ''.join(f'    v{i} = {i}\n' for i in range(300))
        code = compile('def outer():\n' + assignments + '    return lambda: v299\n'
                       + 'class Other:\n    def inner(self): return 1\n', '<test>', 'exec')
        self.assertTrue(any(i.opcode == dis.EXTENDED_ARG for i in dis.get_instructions(code.co_consts[0])))

        def expected(block):
            entries = [i for i in dis.get_instructions(block) if i.opcode != dis.EXTENDED_ARG]
            entries.append(None)
            for child in block.co_consts:
                if isinstance(child, CodeType):
                    entries.extend(expected(child))
            return entries

        self.assertEqual(list(self.scan(code)), expected(code))

    def test_incomplete_or_misordered_disassembly_aborts_analysis(self):
        code = compile('from pathlib import Path', '<test>', 'exec')
        instructions = list(dis.get_instructions(code))
        for invalid in (instructions[:-1], list(reversed(instructions))):
            with self.subTest(invalid=invalid), patch.object(dis, 'get_instructions', return_value=invalid):
                with self.assertRaises(ValueError):
                    list(self.scan(code))


class BuildRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).parent / 'packaging/build-frozen.py'
        spec = importlib.util.spec_from_file_location('build_frozen', path)
        cls.builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.builder)

    def test_only_internal_faults_qualify(self):
        check = self.builder.transient_analysis_error
        self.assertTrue(check(-1073741819, []))
        self.assertFalse(check(0xc000013a, []))  # Ctrl+C
        self.assertTrue(check(1, ['  File "pefile.py"\n',
                                  "AttributeError: 'bool' object has no attribute 'VirtualAddress_adj'\n"]))
        self.assertFalse(check(1, ['FileNotFoundError: missing DLL\n']))
        self.assertFalse(check(1, ['  File "app.py"\n',
                                   "AttributeError: 'bool' object has no attribute 'VirtualAddress_adj'\n"]))

    def test_clean_retry_once_and_propagate_final_status(self):
        for outcomes, expected in (([(1, False)], 1), ([(1, True), (0, False)], 0),
                                   ([(1, True), (1, True)], 1)):
            with self.subTest(outcomes=outcomes), patch.object(self.builder, 'run_attempt', side_effect=outcomes) as run:
                self.assertEqual(self.builder.build(Path('output'), Path('tmp'), Path('spec')), expected)
                self.assertEqual([call.args[1] for call in run.call_args_list],
                                 [Path('tmp') / name for name in ('first', 'retry')[:len(outcomes)]])
